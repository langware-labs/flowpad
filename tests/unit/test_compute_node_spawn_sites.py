"""Fast unit tests for the backend AgenticProcess spawn sites.

Covers:
  - scan_actions.py  ``createProcess``  (_scan_create_process, fresh)
  - scan_actions.py  session resume (_upsert_session_process_impl)

We mock get_current_request_info, AgenticProcess.save, and AgenticProcess.start
so the tests run in milliseconds without a DB or real PTY. The goal is to
validate post-`asset_ref` refactor constructor args (no `source_vfs_path`,
correct field names) and that the action returns a success response.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from flow_sdk.builtin.faas.compute_node import ComputeNode
from flow_sdk.responses.response import ApiSuccessResponse
from tests.utils.harness_installed import funding_not_under_test  # noqa: F401 — a fixture

# Spawn mechanics, not funding: CI has no vendor CLI signed in (tests/utils/harness_installed.py).
pytestmark = pytest.mark.usefixtures("funding_not_under_test")

# ─── Helpers ─────────────────────────────────────────────────────────────────


def _make_compute_node() -> ComputeNode:
    # Real instance so the action's exception/log paths can read self.id without
    # triggering pydantic AttributeError (which would mask the real failure).
    return ComputeNode()


def _make_request_info(body: dict):
    info = MagicMock()
    info.someone_typeid = None
    info.request = MagicMock()
    info.get_post_data = AsyncMock(return_value=body)
    return info


_PATCH_REQ_SCAN = "flow_sdk.builtin.faas.scan_actions.get_current_request_info"


class _InstalledHarness:
    """Base for the ``AgenticProcess`` stand-ins used in ``createProcess`` cases.

    ``_scan_create_process`` refuses before persisting anything when the chosen
    harness isn't installed, and it asks the class itself
    (``AgenticProcess.is_installed``). A fake standing in for AgenticProcess
    there must answer that call, or the pre-flight refuses first and the case
    under test never runs.

    The session-resume fakes below deliberately do NOT inherit it:
    that path has no pre-flight, so requiring the attribute there would assert
    a coupling that doesn't exist.
    """

    @staticmethod
    async def is_installed(worker_type=None) -> bool:
        return True



# ─── createProcess fresh path ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_scan_create_process_fresh_path_constructs_with_post_refactor_fields():
    """_scan_create_process must construct AgenticProcess with the field set
    declared at scan_actions.py:318-328 — and never source_vfs_path."""
    node = _make_compute_node()
    info = _make_request_info(
        {
            "context": {
                "workdir": "/tmp/proj",
                "permission_mode": "bypassPermissions",
                "model": "md",
                "worker_type": "claude_code",
            },
            "visible": True,
        }
    )

    captured: dict = {}

    class FakeProc(_InstalledHarness):
        def __init__(self, **kwargs):
            captured.update(kwargs)
            self._data = kwargs
            self.id = "fresh-1"
            self.type = "agentic_process"
            self.shell_id = None

        async def save(self, owner=None):
            captured["__saved_owner"] = owner

        async def start_pty(self, visible=False, **kwargs):
            captured["__started_visible"] = visible
            return ApiSuccessResponse(data={"id": self.id})

        def model_dump(self, mode=None):
            return {"id": self.id, "type": self.type, "shell_id": self.shell_id, **self._data}

    with patch(_PATCH_REQ_SCAN, return_value=info), patch("flow_sdk.builtin.agentic_process.AgenticProcess", FakeProc):
        resp = await node._scan_create_process()

    assert resp.status == "SUCCESS", resp.message if hasattr(resp, "message") else resp
    assert resp.data["id"] == "fresh-1"
    # Validate post-refactor field set
    expected = {
        "worker_type",
        "instruction_content",
        "cli_config",
        "context_data",
        "workdir",
        "visible",
        "additional_dirs",
        "project_id",
        "target_typeid_str",
    }
    assert expected.issubset(captured.keys()), captured.keys()
    assert captured["workdir"] == "/tmp/proj"
    assert captured["visible"] is True
    assert captured["cli_config"]["model"] == "md"
    assert "source_vfs_path" not in captured
    # Visible processes must be eagerly started so the terminal tab strip
    # gets a fully-attached row in one round-trip.
    assert captured.get("__started_visible") is True


@pytest.mark.asyncio
async def test_create_process_can_leave_the_start_and_the_first_prompt_to_the_view():
    """``start_worker: false``: the tab opens without waiting for the worker. Nothing starts or drains
    here, and the first prompt stays queued for the terminal view's ``open``."""
    calls: list = []

    class UnstartedProc(_InstalledHarness):
        id, type = "unstarted-1", "agentic_process"
        queue = SimpleNamespace(enqueue=lambda prompt, source: calls.append(("queued", prompt)))

        def __init__(self, **kwargs):
            pass

        async def save(self, owner=None):
            calls.append("saved")

        async def start_pty(self, **kwargs):
            calls.append("started")

        def _schedule_queue_drain(self, source):
            calls.append("drained")

        def model_dump(self, mode=None):
            return {"id": self.id}

    context = {"workdir": "/tmp/proj", "worker_type": "claude_code"}
    info = _make_request_info({"context": context, "visible": True, "start_worker": False, "launch_prompt": "hi"})
    with patch(_PATCH_REQ_SCAN, return_value=info), patch(
        "flow_sdk.builtin.agentic_process.AgenticProcess", UnstartedProc
    ):
        answer = await _make_compute_node()._scan_create_process()

    assert answer.data["id"] == "unstarted-1"
    assert calls == ["saved", ("queued", "hi")]


@pytest.mark.asyncio
async def test_scan_create_process_headless_does_not_eagerly_start():
    """Headless (visible=False) processes manage their lifecycle per-turn via
    ``headless_prompt``. Eagerly calling ``start()`` here pre-allocates a
    session_id without ever writing a JSONL, which then makes the next
    ``/prompt`` land on a stale session and emit no assistant turn."""
    node = _make_compute_node()
    info = _make_request_info(
        {
            "context": {"workdir": "/tmp/proj", "worker_type": "claude_code"},
            "visible": False,
        }
    )

    captured: dict = {}

    class FakeProc(_InstalledHarness):
        def __init__(self, **kwargs):
            captured.update(kwargs)
            self._data = kwargs
            self.id = "headless-1"
            self.type = "agentic_process"
            self.shell_id = None

        async def save(self, owner=None):
            captured["__saved_owner"] = owner

        async def start_pty(self, visible=False, **kwargs):
            captured["__started_visible"] = visible
            return ApiSuccessResponse(data={"id": self.id})

        def model_dump(self, mode=None):
            return {"id": self.id, "type": self.type, "shell_id": self.shell_id, **self._data}

    with patch(_PATCH_REQ_SCAN, return_value=info), patch("flow_sdk.builtin.agentic_process.AgenticProcess", FakeProc):
        resp = await node._scan_create_process()

    assert resp.status == "SUCCESS"
    assert resp.data["id"] == "headless-1"
    assert captured["visible"] is False
    # Critical: start_pty() must NOT be called for headless processes.
    assert "__started_visible" not in captured


@pytest.mark.asyncio
async def test_scan_create_process_uses_capability_default_without_overriding_explicit_worker():
    node = _make_compute_node()
    captured: list[dict] = []

    class FakeProc(_InstalledHarness):
        def __init__(self, **kwargs):
            captured.append(kwargs)
            self._data = kwargs
            self.id = f"proc-{len(captured)}"
            self.type = "agentic_process"
            self.shell_id = None

        async def save(self, owner=None):
            return None

        def model_dump(self, mode=None):
            return {"id": self.id, "type": self.type, "shell_id": self.shell_id, **self._data}

    default_info = _make_request_info(
        {
            "context": {"workdir": "/tmp/proj", "env_vars": {"FLOWPAD_TEST_MARKER": "1"}},
            "visible": False,
        }
    )
    explicit_info = _make_request_info(
        {
            "context": {"workdir": "/tmp/proj", "worker_type": "claude_code"},
            "visible": False,
        }
    )

    with (
        patch(
            "flow_sdk.core.capabilities.registry.resolve_default_worker_type",
            AsyncMock(return_value="codex"),
        ),
        patch("flow_sdk.builtin.agentic_process.AgenticProcess", FakeProc),
        # Worker SELECTION is under test, not funding: whether codex is funded on the machine
        # running the suite (it is not installed on most) must not decide this case.
        patch(
            "flow_sdk.builtin.agentic_process.cli_drivers.llm_source.llm_picker_view",
            AsyncMock(return_value=SimpleNamespace(chosen=object(), blocked="")),
        ),
    ):
        with patch(_PATCH_REQ_SCAN, return_value=default_info):
            assert (await node._scan_create_process()).status == "SUCCESS"
        with patch(_PATCH_REQ_SCAN, return_value=explicit_info):
            assert (await node._scan_create_process()).status == "SUCCESS"

    assert captured[0]["worker_type"] == "codex"
    assert captured[0]["cli_config"]["worker_type"] == "codex"
    assert captured[0]["cli_config"]["env_vars"]["FLOWPAD_TEST_MARKER"] == "1"
    assert captured[1]["worker_type"] == "claude_code"
    assert captured[1]["cli_config"]["worker_type"] == "claude"


# ─── createProcess harness pre-flight (FLOWPAD-1971) ─────────────────────────


@pytest.mark.asyncio
async def test_scan_create_process_refuses_missing_harness_with_400_and_creates_nothing():
    """A harness this machine can't run is a 400 — and nothing is persisted.

    The bug: the missing CLI only blew up deep in the spawn, which reached HTTP
    as a bare 500 and left a FAILED row behind for every attempt. Both halves
    are asserted here — the status code the UI keys on, and the absence of any
    construct/save.
    """
    node = _make_compute_node()
    info = _make_request_info(
        {
            "context": {"workdir": "/tmp/proj", "worker_type": "claude_code"},
            "visible": True,
        }
    )

    class FakeProc:
        constructed = False
        saved = False

        @staticmethod
        async def is_installed(worker_type=None) -> bool:
            return False

        def __init__(self, **kwargs):
            FakeProc.constructed = True

        async def save(self, owner=None):
            FakeProc.saved = True

    with patch(_PATCH_REQ_SCAN, return_value=info), patch("flow_sdk.builtin.agentic_process.AgenticProcess", FakeProc):
        resp = await node._scan_create_process()

    assert resp.status == "FAIL", resp
    assert resp.status_code == 400, "a machine-config verdict must not answer 500"
    # The harness's display name, not the internal ``claude_code`` token.
    assert "Claude CLI" in resp.message, resp.message
    assert FakeProc.constructed is False, "refusal must precede any entity construction"
    assert FakeProc.saved is False, "refusal must leave no FAILED row behind"


@pytest.mark.asyncio
async def test_scan_create_process_rejects_unknown_worker_type_with_400():
    """A worker_type this backend doesn't define is a client error, not a 500."""
    node = _make_compute_node()
    info = _make_request_info(
        {
            "context": {"workdir": "/tmp/proj", "worker_type": "not_a_harness"},
            "visible": True,
        }
    )

    with patch(_PATCH_REQ_SCAN, return_value=info):
        resp = await node._scan_create_process()

    assert resp.status == "FAIL", resp
    assert resp.status_code == 400
    assert "not_a_harness" in resp.message


# ─── session resume path ─────────────── ────────────────────────────────────────


@pytest.mark.asyncio
async def test_upsert_session_process_creates_fresh_when_no_existing():
    """When no existing AgenticProcess matches session_id, a new one is built
    with session_id, use_worker_history=True, context_data, project_id —
    no source_vfs_path."""
    node = _make_compute_node()
    info = _make_request_info(
        {
            "sessionId": "sess-new-1",
            "workdir": "/tmp/wd",
        }
    )

    captured: dict = {}

    class FakeProc:
        # get_all returns [] (no existing), so fall through to construct branch
        @classmethod
        async def get_by_session_id(cls, session_id):
            # No existing process for this session → construct branch.
            return None

        def __init__(self, **kwargs):
            captured.update(kwargs)
            self.id = "new-2"
            self.type = "agentic_process"
            self.session_id = kwargs.get("session_id")
            self.cli_config = kwargs.get("cli_config", {}) or {}
            self.workdir = kwargs.get("workdir")
            self.shell_id = None
            self.visible = kwargs.get("visible", False)
            self.worker_type = kwargs.get("worker_type")

        async def reconcile_name(self):
            captured["__name_reconciled"] = True
            return self

        async def save(self, owner=None):
            captured["__saved_owner"] = owner

        async def start_pty(self, visible=False, **kwargs):
            captured["__started_visible"] = visible
            return ApiSuccessResponse(data={"id": self.id})

        def model_dump(self, mode=None):
            return {
                "id": self.id,
                "type": self.type,
                "session_id": self.session_id,
                "cli_config": self.cli_config,
                "workdir": self.workdir,
                "shell_id": self.shell_id,
                "visible": self.visible,
                "worker_type": self.worker_type,
            }

    with patch(_PATCH_REQ_SCAN, return_value=info), patch("flow_sdk.builtin.agentic_process.AgenticProcess", FakeProc):
        resp = await node._upsert_session_process_impl("sess-new-1", "/tmp/wd", None, "claude")

    assert resp.status == "SUCCESS", resp
    # Production returns ``process.model_dump(mode="json")`` directly — there's
    # no ``created`` flag injection in the response (AgenticProcess has no such
    # field). The fresh-vs-resume distinction is verified via captured kwargs.
    assert resp.data["session_id"] == "sess-new-1"
    assert captured["session_id"] == "sess-new-1"
    assert captured["use_worker_history"] is True
    assert "context_data" in captured
    assert "source_vfs_path" not in captured


@pytest.mark.asyncio
async def test_upsert_session_process_returns_existing_on_resume():
    """When an AgenticProcess with the same session_id already exists, return it
    without constructing a new one."""
    node = _make_compute_node()
    info = _make_request_info({"sessionId": "sess-existing"})

    existing = MagicMock()
    existing.id = "existing-id"
    existing.type = "agentic_process"
    existing.session_id = "sess-existing"
    existing.shell_id = "shell-1"
    existing.visible = True
    existing.worker_type = "claude"
    existing.pty_pid = None
    existing.reconcile_name = AsyncMock(return_value=existing)
    # ``_upsert_session_process_impl`` returns ``process.model_dump(mode="json")``
    # to the caller; configure the mock to produce a real dict so the response
    # has ``data["id"] == "existing-id"`` instead of a recursive MagicMock.
    existing.model_dump.return_value = {
        "id": "existing-id",
        "type": "agentic_process",
        "session_id": "sess-existing",
        "shell_id": "shell-1",
        "visible": True,
        "worker_type": "claude",
        "pty_pid": None,
        "created": False,
    }

    class FakeProc:
        constructed = False

        @classmethod
        async def get_by_session_id(cls, session_id):
            return existing

        def __init__(self, **kwargs):
            FakeProc.constructed = True

    with patch(_PATCH_REQ_SCAN, return_value=info), patch("flow_sdk.builtin.agentic_process.AgenticProcess", FakeProc):
        resp = await node._upsert_session_process_impl("sess-existing", None, None, "claude")

    assert resp.status == "SUCCESS"
    assert resp.data["id"] == "existing-id"
    assert resp.data["type"] == "agentic_process"
    assert resp.data["session_id"] == "sess-existing"
    # Production returns ``process.model_dump(mode="json")`` directly; no
    # ``created`` flag is injected. The "no new construction" property is
    # verified via FakeProc.constructed below.
    assert FakeProc.constructed is False, "Should not construct a new entity on resume hit"
