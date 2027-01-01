"""Regression tests for ``AgenticProcess._restart_snapshot`` stability.

The save-hook flips ``restart_required`` when the snapshot at hook-fire-time
differs from ``last_started_hash`` (captured at last successful ``start()``).
For the flag to behave correctly, the snapshot must be **stable** across every
construction / hydration path the entity goes through.

Original bug: the UI's "Start Claude" flow created an AgenticProcess via
``_scan_create_process`` (string ``worker_type``), then a downstream
``check_and_refresh_record`` chain re-hydrated the entity via
``Entity.from_record`` (enum-instance ``worker_type``). The save-hook computed
``str(WorkerType.CLAUDE_CODE)`` → ``"WorkerType.CLAUDE_CODE"`` (Python's
default ``Enum.__str__`` form) instead of the bare value ``"claude_code"`` —
two different snapshot inputs produced two different hashes for what was
otherwise the same entity, and ``restart_required`` flipped True ~700 ms after
a clean start. Fixed by normalizing enum-typed snapshot fields to ``.value``
inside ``_restart_snapshot``.
"""

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.builtin.agentic_process.cli_drivers.codex import CodexAgentOptions
from flow_sdk.flowpad_types.enums.worker_enums import WorkerType


def test_snapshot_stable_across_worker_type_forms():
    """The hash must NOT depend on whether ``worker_type`` arrived as a string
    or a ``WorkerType`` enum instance — both are valid representations of
    the same logical value (the enum's ``.value`` is the str)."""
    p_str = AgenticProcess(worker_type="claude_code")
    p_enum = AgenticProcess(worker_type=WorkerType.CLAUDE_CODE)

    # Both should hash to the same snapshot — different construction paths
    # in the codebase yield different in-memory representations.
    assert p_str._restart_snapshot() == p_enum._restart_snapshot()


def test_snapshot_does_not_use_enum_default_str():
    """Defensive: if ``str(WorkerType.CLAUDE_CODE)`` ever returns the prefixed
    form ``"WorkerType.CLAUDE_CODE"``, the snapshot helper must NOT include
    that form — it must normalize to the plain value ``"claude_code"``.

    This pins the contract so a future refactor of ``_restart_snapshot`` can't
    silently re-introduce the enum/string drift bug.
    """
    # Force the WorkerType field to the enum instance form on the entity.
    # We bypass pydantic coercion via ``object.__setattr__`` since pydantic
    # field validators in this codebase coerce enum input to plain str.
    p = AgenticProcess()
    object.__setattr__(p, "worker_type", WorkerType.CLAUDE_CODE)
    assert p.worker_type is WorkerType.CLAUDE_CODE

    # Sanity: confirm Python's default Enum.__str__ would corrupt the snapshot
    # if used directly.
    assert str(WorkerType.CLAUDE_CODE) == "WorkerType.CLAUDE_CODE"

    # The snapshot must equal the snapshot of the equivalent string form.
    p_str = AgenticProcess(worker_type="claude_code")
    assert p._restart_snapshot() == p_str._restart_snapshot()


@pytest.mark.parametrize(
    "form_a,form_b",
    [
        ("claude_code", WorkerType.CLAUDE_CODE),
        ("codex", WorkerType.CODEX),
        ("auto", WorkerType.AUTO),
        ("simple", WorkerType.SIMPLE),
    ],
)
def test_every_worker_type_member_is_snapshot_stable(form_a, form_b):
    """Cover every WorkerType member — any future addition that uses the
    default ``Enum.__str__`` form will fail this test."""
    p_str = AgenticProcess()
    object.__setattr__(p_str, "worker_type", form_a)
    p_enum = AgenticProcess()
    object.__setattr__(p_enum, "worker_type", form_b)
    assert p_str._restart_snapshot() == p_enum._restart_snapshot()


def test_codex_snapshot_treats_null_and_missing_optional_cli_keys_the_same():
    """Persisted cli_config may omit null fields present in CodexAgentOptions JSON."""
    cli_config_with_nulls = CodexAgentOptions(
        workdir=None,
        session_id=None,
        model=None,
    ).to_json()
    cli_config_missing_nulls = {key: value for key, value in cli_config_with_nulls.items() if value is not None}

    p_nulls = AgenticProcess(
        worker_type="codex",
        cli_config=cli_config_with_nulls,
        workdir="/repo",
        session_id="session-1",
    )
    p_missing = AgenticProcess(
        worker_type="codex",
        cli_config=cli_config_missing_nulls,
        workdir="/repo",
        session_id="session-1",
    )

    assert p_nulls._restart_snapshot() == p_missing._restart_snapshot()


def test_codex_snapshot_ignores_unrecognized_claude_cli_config_fields():
    base = AgenticProcess(worker_type="codex", cli_config={})
    claude_field = AgenticProcess(worker_type="codex", cli_config={"chrome": True})

    assert base._restart_snapshot() == claude_field._restart_snapshot()


def test_codex_snapshot_tracks_codex_worker_fields():
    base = AgenticProcess(worker_type="codex", cli_config={"model": "gpt-5.2"})
    changed = AgenticProcess(worker_type="codex", cli_config={"model": "gpt-5.3"})

    assert base._restart_snapshot() != changed._restart_snapshot()


def test_codex_effort_only_changes_restart_hash_when_explicit():
    process = AgenticProcess(worker_type="codex")
    original = process._restart_snapshot()
    process.cli_config = {"effort": "high"}
    assert process._restart_snapshot() != original
    process.cli_config = {"effort": None}
    assert "effort" not in process._restart_snapshot_payload()["worker"]
    assert process._restart_snapshot() == original


@pytest.mark.parametrize("worker_type", ["claude_code", "codex"])
def test_toggling_flowpad_assistant_changes_restart_snapshot(worker_type):
    """Flipping ``load_flowpad_assistant`` must change the restart snapshot so
    the save-hook flips ``restart_required`` — the toggle's whole point.

    The Flowpad Assistant root is only reflected in ``resolved_add_dirs`` (not
    raw ``additional_dirs``), and the generic snapshot payload hashes the raw
    list. The signal therefore rides on the *worker* payload: both drivers set
    ``cmd.add_dirs = process.resolved_add_dirs`` in ``cli_options`` and include
    ``add_dirs`` in ``to_json``. This test pins that propagation so a future
    refactor can't silently sever the toggle → restart link (the "dir change
    doesn't propagate" failure mode).
    """
    on = AgenticProcess(worker_type=worker_type)
    off = AgenticProcess(worker_type=worker_type)
    on.load_flowpad_assistant = True
    off.load_flowpad_assistant = False

    assert on.assistant_enabled is True
    assert off.assistant_enabled is False
    # The assistant root lands in resolved_add_dirs only when enabled.
    assert on.resolved_add_dirs and not off.resolved_add_dirs
    # Generic payload alone is blind to it (hashes raw additional_dirs)…
    assert on._generic_restart_snapshot_payload(None) == off._generic_restart_snapshot_payload(None)
    # …but the full snapshot (incl. worker add_dirs) is not.
    assert on._restart_snapshot() != off._restart_snapshot()


def test_pty_mode_changes_codex_launch_shape_but_never_restart_hash():
    # The worker argv keys on the *transport intent* (``pty_mode``), NOT on tab
    # ``visible`` (commit 624ddb89): codex's interactive PTY shape differs from
    # its ``codex exec --json`` headless shape, so pty_mode flips the raw launch
    # PAYLOAD (ephemeral/json_stream). But the restart HASH must ignore those
    # transport-derived fields (QA R03): a PTY⇄CLI switch replaces the worker
    # itself, so it must never read as config drift / a phantom "restart
    # required" glow. Both comparators share TRANSPORT_DERIVED_WORKER_FIELDS.
    codex_headless = AgenticProcess(worker_type="codex", pty_mode=False)
    codex_pty = AgenticProcess(worker_type="codex", pty_mode=True)
    headless_worker = codex_headless._restart_snapshot_payload()["worker"]
    pty_worker = codex_pty._restart_snapshot_payload()["worker"]
    assert (headless_worker["ephemeral"], headless_worker["json_stream"]) != (
        pty_worker["ephemeral"],
        pty_worker["json_stream"],
    )
    assert codex_headless._restart_snapshot() == codex_pty._restart_snapshot()

    codex_hidden = AgenticProcess(worker_type="codex", visible=False)
    codex_visible = AgenticProcess(worker_type="codex", visible=True)
    assert codex_hidden._restart_snapshot() == codex_visible._restart_snapshot()

    claude_headless = AgenticProcess(worker_type="claude_code", pty_mode=False)
    claude_pty = AgenticProcess(worker_type="claude_code", pty_mode=True)
    assert claude_headless._restart_snapshot() == claude_pty._restart_snapshot()


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.terminal_chat_flags.rules: FAILING? a terminal is getting the
#       chat's output flags - read this tag's rules before touching ClaudeDriver.cli_options
#       or TRANSPORT_DERIVED_WORKER_FIELDS
# flowpad:endcapsule tag
def test_a_claude_chat_opened_in_a_terminal_drops_the_chat_output_flags():
    chat_config = {"output_format": "stream-json", "verbose": True}
    chat = AgenticProcess(worker_type="claude_code", pty_mode=False, cli_config=chat_config)
    terminal = AgenticProcess(worker_type="claude_code", pty_mode=True, cli_config=chat_config)

    assert "--output-format stream-json" in chat.cmd_line and "--verbose" in chat.cmd_line
    assert "--output-format" not in terminal.cmd_line and "--verbose" not in terminal.cmd_line
    # The switch itself must not light the Restart glow.
    assert chat._restart_snapshot() == terminal._restart_snapshot()

    # A verbose the caller asked for is not the chat's: the terminal keeps it.
    asked = AgenticProcess(worker_type="claude_code", pty_mode=True, cli_config={"verbose": True})
    assert "--verbose" in asked.cmd_line


@pytest.mark.asyncio
async def test_restart_required_flips_on_config_change_and_clears_on_revert():
    """The save-hook maintains ``restart_required`` symmetrically against the
    snapshot-hash contract: a worker-relevant config change while RUNNING flips it
    ON, and reverting that change back to the running worker's hash clears it.

    Fails pre-fix: the hook only flipped the flag ON — a change-then-undo left a
    phantom "restart needed" glow that only a real restart could clear.
    """
    p = AgenticProcess(
        worker_type="claude_code",
        status=ss.READY,
        workdir="/repo/original",
    )
    # Pin the baseline exactly as a successful start_pty() would.
    p.last_started_hash = p._restart_snapshot()
    await p.save()
    assert p.restart_required is False

    # A worker-relevant config change (workdir is in the generic snapshot) → drift → flag ON.
    p.workdir = "/repo/moved"
    await p.save()
    assert p.restart_required is True

    # Revert it → snapshot matches the running worker's hash again → flag clears.
    p.workdir = "/repo/original"
    await p.save()
    assert p.restart_required is False


def test_llm_endpoint_moves_the_restart_hash():
    """Changing which budget a process spends must bounce a live PTY worker.

    The endpoint is baked into the worker's spawn env, so a running worker keeps spending the one it
    started with no matter what the field says — exactly the contract ``mcp_servers`` documents. The
    headless path needs no restart (each turn re-spawns and re-resolves auth), but the hash is the
    same one both paths consult, and flagging a restart nobody needs is the safe direction.
    """
    ENDPOINT = "llm_endpoint-11111111-2222-4333-8444-555555555555"
    unset = AgenticProcess(worker_type="claude_code")
    bound = AgenticProcess(worker_type="claude_code", llm_endpoint_typeid=ENDPOINT)
    assert unset._restart_snapshot() != bound._restart_snapshot()

    same = AgenticProcess(worker_type="claude_code", llm_endpoint_typeid=ENDPOINT)
    assert bound._restart_snapshot() == same._restart_snapshot(), "the same endpoint must not churn the hash"

    other = AgenticProcess(
        worker_type="claude_code", llm_endpoint_typeid="llm_endpoint-22222222-2222-4333-8444-555555555555"
    )
    assert bound._restart_snapshot() != other._restart_snapshot()


@pytest.mark.asyncio
async def test_adding_a_folder_to_a_running_pty_worker_asks_for_a_restart(tmp_path, monkeypatch):
    """The Assets board's "+ Folder…" goes through the ``add-dir`` action. A live PTY
    worker was launched with its ``--add-dir`` set, so a new folder only reaches it
    after a restart — the action must light ``restart_required`` (the toolbar's
    Restart glow), and removing the folder again must put it out."""
    import flow_sdk.builtin.agentic_process.agentic_process as module

    async def no_index(_path):  # the one-shot indexer scan is not under test
        return None

    monkeypatch.setattr(module, "_index_additional_dir", no_index)
    extra = str(tmp_path / "extra")
    p = AgenticProcess(worker_type="claude_code", pty_mode=True, status=ss.READY, workdir=str(tmp_path))
    p.last_started_hash = p._restart_snapshot()
    await p.save()
    assert p.restart_required is False

    await p.add_dir(extra)
    assert p.additional_dirs == [extra]
    assert p.restart_required is True

    await p.remove_dir(extra)
    assert p.restart_required is False


@pytest.mark.asyncio
async def test_opening_the_input_folder_after_launch_never_asks_for_a_restart(tmp_path, monkeypatch):
    """The terminal resolves the process's input folder (the ``input-dir`` GET creates it) as soon
    as a live process is on screen. ``resolved_add_dirs`` mounts that folder once it exists, so if
    it first appeared AFTER the launch snapshot, the very next save saw a new ``--add-dir`` and lit
    the Restart glow on a process nobody had touched — and reverting a real change could never put
    it out. Like the process-assets mount, it is a derived path: its presence is not launch intent."""
    from flow_sdk.builtin.agentic_process.process_io import input_dir

    monkeypatch.setattr(AgenticProcess, "_record_dir", lambda self: tmp_path / "record")
    p = AgenticProcess(worker_type="claude_code", pty_mode=True, status=ss.READY, workdir=str(tmp_path))

    p.last_started_hash = p._restart_snapshot()
    await p.save()
    assert p.restart_required is False

    input_dir(p).mkdir(parents=True, exist_ok=True)  # what the input-dir GET does on screen
    await p.save()
    assert p.restart_required is False
