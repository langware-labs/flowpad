#!/usr/bin/env python3
"""
Pytest configuration and fixtures for flow-cli tests.

Merged from:
- flow-sdk/python/tests/conftest.py (SDK path setup)
- tests/conftest.py (session fixtures: DB init, env, app, async markers)
"""

import asyncio
import atexit
import functools
import logging
import os
import shutil
import subprocess
import threading
import time

import pytest

# Set environment variable for testing
os.environ["TESTING"] = "true"
# A running agent deployment is a loop process the app starts; a test that needs one starts it itself.
os.environ["AGENT_RUN_DEPLOYMENTS"] = "false"
# The local cookie-gate token is created on the first request a backend serves; left on, the first
# in-process request would arm every later API test. Gate tests opt back in (`local_gate` fixture).
os.environ["FLOWPAD_COOKIE_GATE"] = "off"
# A cold subprocess auto-index costs ~1.3-2.3s per trigger once a test created the @local node, so
# default to the thread scanner; subprocess_scan tests select ScanMode.SUBPROCESS directly.
os.environ.setdefault("FLOWPAD_INDEX_SCAN_MODE", "thread")


# -----------------------------------------------------------------------------
# .env.local, minus anything that decides WHICH instance the tests touch.
#
# Only the server entrypoint (flow_sdk/server/run.py) loads the dotenv, so a flag
# put in .env.local — DEEP_TESTING being the one people reach for — silently did
# nothing under pytest: ServiceConfig declares no env_file and reads the process
# environment only. Loading it here is what makes that file mean the same thing
# to a test run as it does to the server.
#
# The exclusions are the whole point, not a caveat. .env.local pins
# FLOW_INSTANCE and LOCAL_SERVER_PORT to a REAL dev instance (oss on 9008), and
# this conftest has just pinned SQLITE_DATABASE_PATH / FS_RECORD_PATH into a
# throwaway run root. Letting those through would hand the suite the developer's
# live database instead of its sandbox — tests would pass while writing into real
# data. A flag is worth importing; a target is not.
#
# `override=False`: an explicitly exported value always wins over the file, so
# `DEEP_TESTING=0 pytest ...` still disables regardless of what .env.local says.
# -----------------------------------------------------------------------------
_ENV_LOCAL_EXCLUDED = frozenset(
    {
        # Which instance / database / server this process talks to.
        "FLOW_INSTANCE",
        "FLOW_HOME",
        "FLOWPAD_TEMP_DIR",
        "SQLITE_DATABASE_PATH",
        "FS_RECORD_PATH",
        "LOCAL_SERVER_PORT",
        "ENV",
        "HOME",
    }
)


def _load_env_local() -> None:
    """Merge .env.local into os.environ, minus the instance/DB selectors."""
    if os.environ.get("FLOWPAD_SKIP_DOTENV", "").lower() == "true":
        return
    try:
        from dotenv import dotenv_values, find_dotenv
    except ImportError:  # dotenv is a server dependency, not a test one
        return
    path = find_dotenv(os.environ.get("ENV", ".env.local"), usecwd=True)
    if not path:
        return
    for key, value in dotenv_values(path).items():
        if value is None or key in _ENV_LOCAL_EXCLUDED or key.startswith("VITE_"):
            continue
        os.environ.setdefault(key, value)


_load_env_local()


# -----------------------------------------------------------------------------
# CRITICAL: sandbox HOME before any flow_sdk import.
#
# Several flow_sdk modules still hard-code `Path.home() / ".claude"` (e.g.
# transcript_analyzer/resolver.py, fs_records/claude/claude_settings/__init__.py,
# fs_records/claude/claude_debug_log.py, server/routes/bootstrap.py). They
# bypass InstanceSettings.claude_home — the
# contract violation flagged at flow_sdk/core/.../system_profile/utils.py:9.
#
# Overriding HOME redirects every Path.home() call (including those direct
# ones AND the InstanceSettings defaults at base_settings.py:210) into an
# empty sandbox. Without this, the indexer's default_roots() walks the real
# user home: 61 real projects × project_folder_walker_fn recursion =
# 272k folder waypoints, 93s wall — blowing every pytest.mark.timeout(30)
# in test_record_get_id.py / test_index_handler.py / test_scan_handler.py.
#
# Done BEFORE the flow_sdk import below so module-level `Path.home()`
# evaluations (e.g. resolver.py:20's `Final[Path]`) pick up the sandbox.
# -----------------------------------------------------------------------------
import tempfile  # noqa: E402
from pathlib import Path as _Path  # noqa: E402

# Compute the per-process run root with the same stdlib-only rule as
# ``flow_sdk.config.init_temp_dir``. This must happen before importing any
# ``flow_sdk`` module: several modules resolve ``Path.home()`` at import time.
_FLOWPAD_TEMP_DIR_RAW = os.environ.get("FLOWPAD_TEMP_DIR")
_FLOWPAD_TEMP_ROOT = (
    _Path(_FLOWPAD_TEMP_DIR_RAW) if _FLOWPAD_TEMP_DIR_RAW else _Path(tempfile.gettempdir()) / "flowpad_temp"
)
_FLOWPAD_TEMP_ROOT.mkdir(parents=True, exist_ok=True)
_TEST_RUN_ROOT = _Path(tempfile.mkdtemp(prefix="pytest-", dir=_FLOWPAD_TEMP_ROOT))
atexit.register(shutil.rmtree, _TEST_RUN_ROOT, ignore_errors=True)
# Pin every path-bearing override before any ``flow_sdk`` module can snapshot
# pytest-env's legacy shared defaults during import.
os.environ["SQLITE_DATABASE_PATH"] = str(_TEST_RUN_ROOT / "flowpad_test.db")
os.environ["FS_RECORD_PATH"] = str(_TEST_RUN_ROOT / "flowpad_test_records")

_TEST_HOME = _TEST_RUN_ROOT / "home"
for _sub in (".claude", ".codex", ".flow"):
    (_TEST_HOME / _sub).mkdir(parents=True, exist_ok=True)
# Stash the pre-sandbox HOME so child conftests can hand it to subprocess
# environments that need real CLI auth (e.g. tests/long_tests/conftest.py
# restoring HOME for tests that spawn the real Claude/Codex CLI). This is
# the actual home Python resolves on POSIX, macOS, AND Windows. Capture it
# before overriding either variable: POSIX ``Path.home()`` reads HOME, while
# Windows reads USERPROFILE (then HOMEDRIVE/HOMEPATH) and ignores HOME.
os.environ.setdefault("FLOWPAD_PRE_SANDBOX_HOME", str(_Path.home()))
os.environ["HOME"] = str(_TEST_HOME)
os.environ["USERPROFILE"] = str(_TEST_HOME)


# -----------------------------------------------------------------------------
# CRITICAL: force keyring to an in-memory backend BEFORE any flow_sdk import.
#
# pytest sets PYTEST_CURRENT_TEST per-test, which makes flow_sdk's instance
# resolver pick instance_name="test". Any test that reaches enable_secrets()
# or instance.sod without the sod_env fixture would otherwise hit the real
# macOS Keychain with the brand-new "Flowpad.ai.sod_key" service — and if the
# login keychain is in any unusual state, macOS pops a *catastrophic*
# "Keychain Not Found" dialog (which offers "Reset To Defaults" → wipes ALL
# stored passwords). The dialog re-pops per test on Cancel.
#
# This in-memory backend is registered BEFORE any flow_sdk import so the
# real OS keychain is never reachable from the test process. Per-test
# sod_env fixture monkeypatches keyring.get_password/set_password on top of
# this; both layers are belt-and-suspenders.
# -----------------------------------------------------------------------------
import keyring  # noqa: E402
from keyring.backend import KeyringBackend  # noqa: E402
from keyring.errors import PasswordDeleteError  # noqa: E402


class _InMemoryKeyring(KeyringBackend):
    """Process-local in-memory keyring backend.

    Replaces the real OS keyring globally for the test session. Tests that
    need to inspect keyring contents directly can read ``_InMemoryKeyring._store``.
    """

    priority = 1  # type: ignore[assignment]
    _store: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self._store.get((service, username))

    def set_password(self, service, username, password):
        self._store[(service, username)] = password

    def delete_password(self, service, username):
        if (service, username) not in self._store:
            raise PasswordDeleteError(f"no entry for {service}/{username}")
        del self._store[(service, username)]


keyring.set_keyring(_InMemoryKeyring())

# Force the SOD-key path to use the (in-memory) keyring above rather than
# shelling out to the vendored, signed flow-rs binary — which, once committed,
# IS present in the source tree and would otherwise reach the REAL OS keychain
# (defeating the in-memory backend and risking the catastrophic dialog above).
# See flow_sdk/flow_rs_binary.py::vendored_flow_rs_enabled.
os.environ["FLOWPAD_DISABLE_VENDORED_FLOW_RS"] = "1"

# Pin the disk-I/O kernel to its Python backend, so no test selects the Rust
# backend by accident. A test that wants it sets the variable itself.
os.environ["FLOWPAD_DISKIO_BACKEND"] = "python"

# Neutralize inherited Electron-desktop env for the test session. When the suite
# is launched from inside the Flowpad desktop app's PTY (an agentic-process
# worker), the desktop exports these vars and they leak into the tests:
#   FLOWPAD_DESKTOP   flips the consent gate into its desktop-only branch
#                     (is_secrets_enabled marker-only => False)
#   SOD_ENC_KEY       makes sod_key resolve to a fixed env key that bypasses the
#                     keychain entirely (breaks keychain-loss/recovery tests)
#   DEPLOY_ENV        leaks "desktop" — an invalid value for tooling that parses it
# Default the session to a clean non-desktop env; tests that exercise these paths
# set the vars themselves via monkeypatch. Listed explicitly so the next leak is a
# one-line addition here rather than another scattered special case.
for _inherited in ("FLOWPAD_DESKTOP", "SOD_ENC_KEY", "DEPLOY_ENV"):
    os.environ.pop(_inherited, None)

from flow_sdk.config import FLOWPAD_TEMP_DIR

# Keep the pre-import bootstrap rule in lockstep with ``flow_sdk.config``.
assert _Path(FLOWPAD_TEMP_DIR) == _FLOWPAD_TEMP_ROOT


def pytest_configure(config):
    """Root every pytest-owned writable path under this process's run root."""
    # pytest-env applies the legacy shared DB value from pytest.ini during
    # startup. Reassert the per-process paths during root configuration so
    # API cleanup and any pre-fixture settings lookup cannot touch another run.
    os.environ["SQLITE_DATABASE_PATH"] = str(_TEST_RUN_ROOT / "flowpad_test.db")
    os.environ["FS_RECORD_PATH"] = str(_TEST_RUN_ROOT / "flowpad_test_records")
    if not getattr(config.option, "basetemp", None):
        config.option.basetemp = str(_TEST_RUN_ROOT / "tmp")


# -----------------------------------------------------------------------------
# The working directory is sandboxed like HOME and the database.
#
# "Which project am I in?" is answered from the working directory, and an agent
# step with no project gets one made for the folder it runs in. With the checkout
# as the working directory, one such test mounted a project ON the checkout, and
# every later test that saved an asset outside a request wrote it into the real
# `agentic-assets/`. Tests run from a throwaway folder instead; a test that needs
# a file of the repo names it from `__file__`.
#
# Each test gets a folder of its own (`_own_working_directory`): a project one test
# mounts on its folder is then no ancestor of the next test's. Session fixtures run
# from a shared throwaway folder, entered after collection so test modules are
# imported from the checkout as ever. The checkout stays importable for child
# processes through PYTHONPATH, as it was through the working directory.
# -----------------------------------------------------------------------------
_REPO_ROOT = _Path(__file__).resolve().parent.parent
_UNTRACKED_AT_START = pytest.StashKey[set]()
_TARGET_ENV_AT_START = pytest.StashKey[dict]()
_TEST_CWD = _TEST_RUN_ROOT / "cwd"


def _untracked_in_checkout() -> set[str]:
    listed = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard"],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
    )
    return set(listed.stdout.splitlines()) if listed.returncode == 0 else set()


def _target_env() -> dict[str, str | None]:
    return {key: os.environ.get(key) for key in _ENV_LOCAL_EXCLUDED}


def pytest_sessionstart(session):
    session.config.stash[_UNTRACKED_AT_START] = _untracked_in_checkout()
    session.config.stash[_TARGET_ENV_AT_START] = _target_env()


def pytest_collection_finish(session):
    # Importing a test module must not re-target the run. A module that loads `.env.local` itself
    # (a script's import-time `load_dotenv(override=True)`) moves FLOW_INSTANCE for every test after
    # it, and which tests pass then depends on which modules were collected.
    before = session.config.stash[_TARGET_ENV_AT_START]
    moved = {key: (before[key], now) for key, now in _target_env().items() if now != before[key]}
    if moved:
        raise pytest.UsageError(
            f"A test module's import changed what this run targets, as {{name: (before, after)}}: {moved}. "
            "Import it with FLOWPAD_SKIP_DOTENV=true."
        )
    _TEST_CWD.mkdir(parents=True, exist_ok=True)
    os.chdir(_TEST_CWD)
    os.environ["PYTHONPATH"] = os.pathsep.join(filter(None, [str(_REPO_ROOT), os.environ.get("PYTHONPATH")]))


@pytest.fixture(autouse=True)
def _own_working_directory(monkeypatch):
    # Beside the test's `tmp_path`, never inside it: tests count what is in theirs.
    monkeypatch.chdir(tempfile.mkdtemp(dir=_TEST_CWD))


def pytest_terminal_summary(terminalreporter, config):
    """Name every file the run left in the checkout; in CI, fail the run for it.

    Only CI fails: a developer's checkout is shared, and a file another session made
    while the tests ran is not this run's doing.
    """
    left = sorted(_untracked_in_checkout() - config.stash[_UNTRACKED_AT_START])
    if not left:
        return
    terminalreporter.section("files left in the checkout", sep="=", red=True, bold=True)
    for path in left:
        terminalreporter.line(path)
    terminalreporter.line("A test wrote into the real checkout. Tests write under tmp_path only.")
    if os.environ.get("CI"):
        terminalreporter._session.exitstatus = pytest.ExitCode.TESTS_FAILED


from pytest_asyncio import is_async_test


def pytest_addoption(parser):
    parser.addoption(
        "--long",
        action="store_true",
        default=False,
        help="Also run tests marked `long` (>1s), which the unit tier deselects by default.",
    )


def _apply_adjustable_timeout(config, items) -> None:
    """Add ADJUSTABLE_TIMEOUT to every test's timeout: its own ``@pytest.mark.timeout`` if it has one, else the global
    ``--timeout``. Public API only - the adjusted value goes on as a closer marker, the committed values stay untouched."""
    from tests import adjustable_timeout
    from tests.adjustable_timeout import ADJUSTABLE_TIMEOUT, adjusted

    if not ADJUSTABLE_TIMEOUT:
        return
    global_timeout = config.getoption("timeout", default=None)
    for item in items:
        marker = item.get_closest_marker("timeout")
        base = marker.args[0] if marker is not None and marker.args else (marker.kwargs.get("timeout") if marker else global_timeout)
        if not base:  # 0 / None: the test has no limit, leave it so
            continue
        kwargs = {k: v for k, v in (marker.kwargs if marker else {}).items() if k != "timeout"}
        item.add_marker(pytest.mark.timeout(adjusted(float(base)), **kwargs), append=False)
    if not config.pluginmanager.has_plugin(_GrowingCap.NAME):
        cap = _GrowingCap()
        config.pluginmanager.register(cap, _GrowingCap.NAME)
        adjustable_timeout.grow_running_test = cap.grow


class _GrowingCap:
    """With ADJUSTABLE_TIMEOUT on, a running test's cap grows by the slack each ``adjusted()`` wait inside it adds:
    the hook above adds it to the cap once, while a test can hold several waits. pytest-timeout's own hooks only -
    the timer is re-armed with what was left of it plus the slack."""

    NAME = "adjustable-timeout-growing-cap"

    def __init__(self) -> None:
        self.item = None
        self.settings = None
        self.deadline = 0.0
        self.rearming = False

    @pytest.hookimpl(tryfirst=True, optionalhook=True)
    def pytest_timeout_set_timer(self, item, settings):
        self.item, self.settings = item, settings
        self.deadline = time.monotonic() + settings.timeout
        # Returns None: pytest-timeout's own hook arms the timer.

    @pytest.hookimpl(tryfirst=True, optionalhook=True)
    def pytest_timeout_cancel_timer(self, item):
        if not self.rearming:
            self.item = self.settings = None

    def grow(self, seconds: float) -> None:
        item, settings = self.item, self.settings
        if item is None:
            return  # not inside a timed test (collection, a module constant)
        if settings.method == "signal" and threading.current_thread() is not threading.main_thread():
            return  # a SIGALRM timer is re-armed only from the main thread
        left = self.deadline - time.monotonic()
        if left <= 0:
            return
        hook = item.config.hook
        self.rearming = True
        try:
            hook.pytest_timeout_cancel_timer(item=item)
            hook.pytest_timeout_set_timer(item=item, settings=settings._replace(timeout=left + seconds))
        finally:
            self.rearming = False


def pytest_collection_modifyitems(config, items):
    _apply_adjustable_timeout(config, items)
    pytest_asyncio_tests = (item for item in items if is_async_test(item))
    session_scope_marker = pytest.mark.asyncio(loop_scope="session")
    for async_test in pytest_asyncio_tests:
        async_test.add_marker(session_scope_marker, append=False)

    # The `long` tier is a runtime classification, and it has two forms: a whole
    # FILE under tests/long_tests/, or a single test marked `long` that lives
    # next to fast siblings it shares fixtures with. Carving those few tests into
    # their own modules would fork the fixtures for no gain, so the marker is the
    # seam instead — same tier, no file surgery.
    #
    # Deselect (not skip): a skip still reports as a test and buries the fast
    # tier's signal in noise. `--long` opts back in; an explicit `-m` means the
    # caller already stated a selection, so leave it alone.
    #
    # Repo-wide on purpose, not by accident of this file's location: the ceiling
    # is a property of the fast tier, and tests/api has the same one. Only the
    # DEFAULT run is trimmed — CI and the release gate both pass --long, so a
    # marker never removes a test from the gate, only from the inner loop.
    if config.getoption("--long") or config.getoption("-m"):
        return
    kept, deselected = [], []
    for item in items:
        (deselected if item.get_closest_marker("long") else kept).append(item)
    if deselected:
        config.hook.pytest_deselected(items=deselected)
        items[:] = kept


@pytest.fixture(autouse=True)
def _isolate_capability_discovery():
    """Keep the process-global capability dict from leaking between tests.

    ``discovery._VALUES`` is module state for the whole process, and resolution
    now MEMOIZES what it finds (a CLI resolved from PATH is recorded so it is
    probed once). That is right in production and wrong across tests: a test
    that resolves ``claude`` would leave it discovered for every test after it,
    so a later test asserting "not installed" would pass or fail on ordering.
    ``monkeypatch`` cannot cover it — the writes go through
    ``set_capability_value``, not through a patched attribute.

    Snapshot and restore; a dict copy per test is far cheaper than an
    order-dependent flake.
    """
    from flow_sdk.core.capabilities import discovery as _discovery

    before = dict(_discovery._VALUES)
    try:
        yield
    finally:
        _discovery._VALUES.clear()
        _discovery._VALUES.update(before)


@pytest.fixture(autouse=True)
async def _end_the_loop_like_asyncio_run():
    """Cancel every task still pending on the test's loop, and let each unwind, before the loop closes.

    pytest-asyncio ends a test's loop with a bare ``loop.close()``: a task still running — a
    fire-and-forget ``create_task`` like ``stream_inbox.touch``'s recompute — is destroyed where it
    stands, its ``finally`` never runs, and a write transaction it had open is never rolled back. The
    sqlite handle keeps the writer lock for the rest of the session and the next test's first write
    waits out ``busy_timeout`` into "database is locked". ``asyncio.run`` cancels and drains pending
    tasks before closing; this does the same, on the test's own loop. ``_drop_leftover_bus_tasks``
    covers what this cannot see: tasks left on OTHER loops (a session loop, a sync test's own).

    Repeated until none are pending: cancelling a task can start another one from its done-callback
    (``register_prompt_task`` starts the turn's follow-up there), and one look would miss it.
    """
    yield
    await _cancel_pending_tasks()
    # The pool's queue binds to the loop that first awaits it, and bare ``asyncio`` tests use their own loop:
    # dispose before this one closes, so the next test gets an unbound pool (~1 ms/test).
    if _test_db_driver is not None and _test_db_driver.engine is not None and _test_db_driver.config.pooled:
        try:
            await _test_db_driver.engine.dispose()
        except RuntimeError:
            _test_db_driver.engine.sync_engine.dispose(close=False)
        # Disposing waits, and a terminal's own thread can report its exit meanwhile, which starts a
        # database read here. Left half way when the loop closes, it is torn down by the garbage
        # collector inside whichever read runs then: ``GeneratorExit`` in an unrelated test.
        await _cancel_pending_tasks()


async def _cancel_pending_tasks():
    while pending := asyncio.all_tasks() - {asyncio.current_task()}:
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)


@pytest.fixture(autouse=True)
def _restore_main_thread_event_loop():
    """Keep the main thread's event-loop slot usable across the whole run.

    A sync test that calls ``asyncio.run(...)`` leaves the thread with NO
    current loop (``asyncio.run`` closes its loop and unsets it on exit), so —
    under pytest-randomly's shuffled order — any later session-loop async test
    dies with "There is no current event loop in thread 'MainThread'". Restore
    a fresh loop whenever a test leaves the slot empty or closed.
    """
    yield
    import asyncio as _asyncio

    _drop_leftover_bus_tasks()
    try:
        loop = _asyncio.get_event_loop_policy().get_event_loop()
        closed = loop.is_closed()
    except RuntimeError:
        closed = True
    if closed:
        _asyncio.set_event_loop(_asyncio.new_event_loop())


def _drop_leftover_bus_tasks():
    """Stop tag-bus and detached tasks a test left running when it ended.

    ``TagBus._dispatch`` keeps every async handler task in ``bus._INFLIGHT`` and
    ``create_detached_task`` keeps detached tasks in ``detached._DETACHED`` until
    they finish (so neither can be garbage-collected mid-flight). A task still
    running when its test's loop closes never finishes, and never leaves its set.
    It then poisons every later test that drains the set: the stream inbox projection
    (armed process-wide once any test boots the app) answers a git source's
    ``sync.completed`` with an ``_on_sync`` reconcile against that test's own
    ``git_db``, the fixture closes the loop and the driver under it, and
    ``test_tag_triggers._settle`` later gathers the stranded task — "The future
    belongs to a different loop" — with every writer after it hitting
    "database is locked".

    A task on a closed loop can never run again, so it is dropped. One on an idle
    loop is cancelled ON that loop, so its ``finally`` blocks release what they
    hold. A task on a still-running loop (e.g. a session-scoped threaded server)
    is left alone. Nothing here waits on a budget. Tasks on the TEST's own loop
    are drained before it closes by ``_end_the_loop_like_asyncio_run``.
    """
    import asyncio as _asyncio
    import sys as _sys

    task_sets = []
    bus = _sys.modules.get("flow_sdk.tags.bus")
    if bus is not None:
        task_sets.append(bus._INFLIGHT)
    detached = _sys.modules.get("flow_sdk.request_context.detached")
    if detached is not None:
        task_sets.append(detached._DETACHED)
    if not task_sets:
        return
    by_loop: dict = {}
    for task_set in task_sets:
        for task in list(task_set):
            if task.done():
                task_set.discard(task)
                continue
            loop = task.get_loop()
            if loop.is_closed():
                task_set.discard(task)
            elif not loop.is_running():
                by_loop.setdefault(loop, []).append((task_set, task))
    for loop, entries in by_loop.items():
        tasks = [task for _, task in entries]
        for task in tasks:
            task.cancel()
        loop.run_until_complete(_asyncio.gather(*tasks, return_exceptions=True))
        for task_set, task in entries:
            task_set.discard(task)


def async_context(func):
    """Decorator to run async tests with proper async event loop."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            loop = asyncio.get_event_loop()
            if loop.is_closed():
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
        except RuntimeError:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
        return loop.run_until_complete(func(*args, **kwargs))

    return wrapper


# ==================== Session-scoped fixtures ====================


@pytest.fixture(scope="session", autouse=True)
def clean_claude_temp_projects():
    """Remove temp-path Claude projects before and after the test session."""
    import asyncio

    from flow_sdk.fs_store.operations.claude_project import clean_temp_projects

    asyncio.get_event_loop().run_until_complete(clean_temp_projects())
    yield
    asyncio.get_event_loop().run_until_complete(clean_temp_projects())


@pytest.fixture(scope="session", autouse=True)
def load_env():
    """Load environment variables before any tests run."""
    from flow_sdk.cli.env_loader import cli_init

    cli_init()


_test_db_driver = None
_test_db_initialized = False


@pytest.fixture(scope="session", autouse=True)
async def initialize_test_db(tmp_path_factory):
    """Initialize test database once per session."""
    global _test_db_driver, _test_db_initialized

    logging.basicConfig(level=logging.WARNING)

    from flow_sdk.db.drivers.db_driver import DBConfig, _driver_instances
    from flow_sdk.db.drivers.sqlite import SQLiteDBDriver

    # Use a temp file instead of :memory:
    tmp_dir = tmp_path_factory.mktemp("db")
    db_path = str(tmp_dir / "test.db")

    # Pooled like production: NullPool opened an aiosqlite thread and 7 PRAGMAs on every DB operation
    # (~1,300+ connects per multi-turn API test), starving concurrent pytest workers.
    config = DBConfig(database=db_path, pooled=True)
    driver = SQLiteDBDriver(config)
    _driver_instances["sqlite"] = driver
    _test_db_driver = driver
    _test_db_initialized = True

    await driver.open()

    # Force-rebind the LazyDBDriver caches on DBEntity / DBRelationship to this
    # test driver. Order-of-fixture hazard: an earlier session-autouse fixture
    # (e.g. clean_claude_temp_projects) can hit `cls._db` before this fixture
    # runs, which freezes the descriptor onto whichever driver was in
    # `_driver_instances` at that time. Overwriting `_driver_instances` here
    # is not enough — once LazyDBDriver has set the attribute on the owning
    # class, subsequent accesses bypass the registry. Re-assigning here keeps
    # entity queries pointed at the schema this fixture just created.
    from flow_sdk.db.db_entity import DBEntity
    from flow_sdk.db.db_relationship import DBRelationship

    DBEntity._db = driver
    DBRelationship._db = driver

    yield driver

    # Cleanup: close the driver to stop aiosqlite worker threads
    await driver.close()


@pytest.fixture(scope="session")
def app():
    """Get the FastAPI app instance."""
    from flow_sdk.server.app import app as minihub_app

    return minihub_app


@pytest.fixture(autouse=True)
def isolated_records_root(tmp_path, monkeypatch):
    """Redirect the default records root to a temp dir for every test.

    Sets FS_RECORD_PATH env var (which BaseInstanceSettings.from_env reads)
    and resets the cached singleton so the next get_instance_settings()
    rebuilds with the new path. Mirrors the per-instance contract — no
    module-level mutation, the InstanceSettings singleton is the single
    source of truth.
    """
    from flow_sdk.instance_settings import reset_instance_settings  # noqa: PLC0415

    from flow_sdk.builtin.agentic_process import transcript_cache  # noqa: PLC0415

    monkeypatch.setenv("FS_RECORD_PATH", str(tmp_path / "records"))
    reset_instance_settings()
    # Transcript locations remembered by one test are paths under ITS tmp dir.
    transcript_cache.clear()
    yield tmp_path / "records"
    transcript_cache.clear()
    reset_instance_settings()


# ----------------------------------------------------------------------
# Phase C: per-instance sod sandbox — usable from every test directory.
#
# Sets up FLOW_HOME=<tmp_path>, FLOW_INSTANCE=test-<uuid>, in-memory keyring
# for the per-instance Fernet key, and calls enable_secrets() so the consent
# gate is open. Yields the active InstanceSettings.
#
@pytest.fixture
def local_gate(tmp_path, monkeypatch):
    """The local cookie-gate token turned on: off switch cleared, token file under
    tmp_path. Yields the token file's path (not yet created)."""
    import flow_sdk.server.middleware.cookie_gate_middleware as gate
    from flow_sdk.instance_settings import cookie_gate

    path = tmp_path / "instance" / ".cookie_gate"
    monkeypatch.delenv(gate.OFF_SWITCH_ENV, raising=False)
    monkeypatch.setattr(cookie_gate, "_token_path", lambda: path)
    yield path


# Replaces the per-file ``memory_keyring`` fixtures that patched
# ``credentials_mod.keyring`` — that import is gone in Phase C.
# ----------------------------------------------------------------------


@pytest.fixture
def sod_env(monkeypatch, tmp_path):
    import uuid as _uuid
    from pathlib import Path

    instance_name = f"test-{_uuid.uuid4().hex[:8]}"
    # FLOW_HOME inside the temp home, as ~/.flow sits in ~: a project made in tmp_path is then not inside Flowpad state.
    monkeypatch.setenv("FLOW_HOME", str(tmp_path / ".flow"))
    monkeypatch.setenv("FLOW_INSTANCE", instance_name)
    monkeypatch.delenv("FLOWPAD_DEV", raising=False)
    monkeypatch.delenv("FLOWPAD_TEST", raising=False)

    from flow_sdk.instance_settings import (
        get_instance_settings,
        reset_instance_settings,
    )

    reset_instance_settings()

    store: dict[tuple[str, str], str] = {}
    import keyring as _keyring
    import keyring.errors as _keyring_errors

    def _get(service, account):
        return store.get((service, account))

    def _set(service, account, value):
        store[(service, account)] = value

    def _del(service, account):
        if (service, account) not in store:
            raise _keyring_errors.PasswordDeleteError("not in fake")
        del store[(service, account)]

    monkeypatch.setattr(_keyring, "get_password", _get)
    monkeypatch.setattr(_keyring, "set_password", _set)
    monkeypatch.setattr(_keyring, "delete_password", _del)

    from flow_sdk.fs_store import set_default_records_root

    set_default_records_root(Path(tmp_path) / "records")

    from flow_sdk.cli.auth.secrets import enable_secrets

    assert enable_secrets() is True

    yield get_instance_settings()
    reset_instance_settings()
