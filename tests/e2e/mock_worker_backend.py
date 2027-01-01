"""A real backend whose agent turns run on ``MockDriver`` — for browser validation with no model.

The same backend ``scripts/instance_ctl.sh`` starts (``flow_sdk.server.run``), with one test seam
applied first: every agentic process gets ``tests/utils/mock_worker.py``'s ``MockDriver``, which runs
a real headless turn and answers ``Mock reply: <prompt>``. Nothing in the product knows about it.

Replace an instance's backend with it (the launcher's env file carries the ports and identity)::

    scripts/instance_ctl.sh launch <name> --keep-env      # then stop just its backend
    set -a; source .env.<name>.local; set +a
    uv run python tests/e2e/mock_worker_backend.py

``flow_sdk.server.run`` serves the app object in-process when reload is off — which the launcher's
env sets (``MINIHUB_RELOAD=False``) — so the patch below is the one every turn sees.
"""
from __future__ import annotations

import importlib
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

import flow_sdk.builtin.agentic_process.agentic_process as agentic_process  # noqa: E402
from flow_sdk.builtin.agentic_process import cli_drivers  # noqa: E402
from flow_sdk.builtin.agentic_process.cli_drivers import cli_worker_base_driver  # noqa: E402
from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: E402
from flow_sdk.flowpad_types.vendors import VENDORS  # noqa: E402
from flow_sdk.server import run  # noqa: E402
from tests.utils.fake_cli import write_fake_cli_stub  # noqa: E402
from tests.utils.mock_worker import MockDriver  # noqa: E402


async def _installed() -> bool:
    return True


_STAND_IN = """#!/bin/sh
case "$*" in
  --version*) echo "9.9.9"; exit 0;;
  "auth status"*) echo '{{"loggedIn": true}}'; exit 0;;
  "login status"*|"providers list"*) exit 0;;
esac
echo "{name} $*" >> "{log}"
echo "{name} does not run in tests" >&2
exit 97
"""


def _no_real_cli() -> str:
    """Nothing here starts a real agent: every agent CLI is a stand-in that notes it was started and fails. The
    driver has no terminal of its own, so a screen that opens one would otherwise start the person's own Claude,
    with their login and their connectors. Each start is a line in ``$MOCK_REAL_LAUNCHES``. Asked for its version
    or its login it answers as a signed-in install does, or nothing could be launched from the UI."""
    folder = Path(tempfile.mkdtemp(prefix="flowpad-mock-bin-"))
    log = os.environ.setdefault("MOCK_REAL_LAUNCHES", str(folder / "launches.log"))
    for vendor in VENDORS:
        write_fake_cli_stub(folder, vendor.key, _STAND_IN.format(name=vendor.key, log=log))
    os.environ["PATH"] = f"{folder}{os.pathsep}{os.environ.get('PATH', '')}"
    # Discovery finds the real one wherever it is installed, and its folder goes first on a worker's PATH.
    cli_drivers.worker_bin_folder = cli_worker_base_driver.worker_bin_folder = lambda _worker_type: str(folder)
    return log


def main() -> None:
    # The same knobs as tests/utils/mock_flow_cli.py, so a test can run the backend's agents on a
    # behavior of its own: ``MOCK_BEHAVIOR`` (``module:function``) and ``MOCK_TRANSCRIPTS``.
    spec = os.environ.get("MOCK_BEHAVIOR", "")
    root = Path(os.environ.get("MOCK_TRANSCRIPTS") or tempfile.mkdtemp(prefix="flowpad-mock-worker-"))
    if spec:
        module, _, name = spec.partition(":")
        driver = MockDriver(root, behavior=getattr(importlib.import_module(module), name))
    else:
        driver = MockDriver(root)
    agentic_process.get_driver = lambda _worker_type: driver
    # Every worker IS the mock now, so every worker is installed: without this the install gate asks the
    # mock's name of PATH, finds nothing, and a worker can never be launched from the UI.
    agentic_process.AgenticProcess.is_installed = classmethod(lambda cls, worker_type=None: _installed())
    print(f"[mock-worker] no real agent CLI can start; attempts are noted in {_no_real_cli()}", flush=True)
    print(f"[mock-worker] every agent turn answers from MockDriver ({driver.transcript_root})", flush=True)
    if os.environ.get("MOCK_MESSAGE_CLASSIFIER"):
        from tests.utils.message_tag_classifier import install  # noqa: PLC0415

        install()
        print("[mock-message-classifier] acceptance automation callbacks registered", flush=True)
    if os.environ.get("MOCK_DECISION"):
        # The Decision API doubled at the hub's two seams (the same double the unit tests use): a rule's
        # `if` is answered in Jev's wire shape with no vendor, so a browser can walk a stream stream inbox automation.
        from tests.utils.decision_double import seams  # noqa: PLC0415

        state = {"status": 200, "invoked": [], "answers": {}, "match": bool(os.environ.get("MOCK_DECISION_MATCH"))}
        _call, _send = seams(state)
        original_call, original_try_call, original_send = HubProxy.call, HubProxy.try_call, HubProxy.send

        async def decision_call(method, entity_type, *args, **kwargs):
            if str(entity_type) == "api_endpoint":
                return await _call(method, entity_type, *args, **kwargs)
            return await original_call(method, entity_type, *args, **kwargs)

        async def decision_try_call(method, entity_type, *args, **kwargs):
            if str(entity_type) == "api_endpoint":
                return await _call(method, entity_type, *args, **kwargs)
            return await original_try_call(method, entity_type, *args, **kwargs)

        async def decision_send(method, url, **kwargs):
            if "/api_endpoint/" in str(url) and "/invoke/" in str(url):
                return await _send(method, url, **kwargs)
            return await original_send(method, url, **kwargs)

        # Only the Decision API is doubled. Memberships, subscription status and
        # other normal app traffic keep their real local-hub response contracts.
        HubProxy.call = staticmethod(decision_call)
        HubProxy.try_call = staticmethod(decision_try_call)
        HubProxy.send = staticmethod(decision_send)
        print("[mock-decision] the Decision API answers from the double (yes 0.9, first option, mid score)", flush=True)
    run.main()


if __name__ == "__main__":
    main()
