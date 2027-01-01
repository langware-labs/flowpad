"""Every boot lift runs before the startup starts anything else.

A lift may write through its own connection, on the event loop. If a task of that loop holds the write lock
then, it can never commit, and both wait until SQLite gives up: every start froze for 16 s.
"""

import asyncio
import inspect

import pytest

from flow_sdk.server import app


class _Reached(BaseException):
    """Ends the startup once the lifts are done: the rest of a boot is not this test's."""


async def test_nothing_else_runs_while_the_boot_lifts_do(monkeypatch):
    # Process-wide effects of a server start that would outlive this test.
    for effect in (
        "flow_sdk.context.mark_server_process",
        "flow_sdk.instance_settings.cookie_gate.install_gate_opener",
        "flow_sdk.activity.emit.install",
        "flow_sdk.service_log.init_dev_file_logging",
        "flow_sdk.config.set_server_info",
    ):
        monkeypatch.setattr(effect, lambda *_: None)
    before, beside, run_lifts = asyncio.all_tasks(), {}, app._run_boot_lifts

    async def lift(module, _label):
        beside[module] = [task.get_name() for task in asyncio.all_tasks() - before]

    async def lifts_then_stop():
        await run_lifts()
        raise _Reached

    monkeypatch.setattr(app, "_boot_lift", lift)
    monkeypatch.setattr(app, "_run_boot_lifts", lifts_then_stop)
    with pytest.raises(_Reached):
        await app._on_server_startup()

    assert "migration_2026_12_statement_docs" in beside
    assert not any(beside.values()), beside
    # No lift is left behind among the steps that start things.
    assert "_lift" not in inspect.getsource(app._on_server_startup).replace("_run_boot_lifts", "")
