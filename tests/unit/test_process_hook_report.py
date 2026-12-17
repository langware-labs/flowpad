"""The process hook report runs at the end of every turn, so it must not load the CLI."""

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.cli import process_hook_report
from flow_sdk.hook_outcome import HOOK_OUTCOME_KEY

#: What made one report cost ~1,000 modules: the CLI, the entity layer, and the HTTP / schema libraries.
HEAVY = {
    "typer",
    "pydantic",
    "httpx",
    "requests",
    "fastapi",
    "starlette",
    "sqlalchemy",
    "flow_sdk.cli.flow_cli",
    "flow_sdk.builtin",
}

RUN = (
    "import atexit, sys\n"
    f"atexit.register(lambda: print('HEAVY', sorted({HEAVY!r} & set(sys.modules)), file=sys.stderr))\n"
    "from flow_sdk.cli import cli_main; cli_main()"
)


def test_a_process_report_applies_the_answer_without_loading_the_cli(tmp_path):
    seen = []

    class Backend(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, dict(self.headers), body))
            outcome = {"exit_code": 2, "stdout": {"decision": "block"}, "stderr": "why"}
            answer = json.dumps({"data": {HOOK_OUTCOME_KEY: outcome}}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Backend)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    instance = tmp_path / "instances" / "hooktest"
    instance.mkdir(parents=True)
    (instance / "server.json").write_text(json.dumps({"port": server.server_port}))
    (instance / ".cookie_gate").write_text("s3cret")
    process_id = str(mint_uuid())
    env = {
        **os.environ,
        "FLOW_HOME": str(tmp_path),
        "FLOW_INSTANCE": "hooktest",
        "FLOWPAD_SKIP_DOTENV": "true",
        "FLOWPAD_EXECUTION_SCOPE": json.dumps([{"type": "agentic_process", "id": process_id}]),
    }
    env.pop("FS_RECORD_PATH", None)
    args = ["hooks", "report", "--process-id", process_id, "--wait-for-response"]
    try:
        done = subprocess.run(
            [sys.executable, "-c", RUN, *args],
            input='{"hook_event_name": "Stop"}',
            env=env,
            capture_output=True,
            text=True,
        )
    finally:
        server.shutdown()
        server.server_close()

    ((path, headers, body),) = seen
    assert path == "/api/v1/webhook/listen"
    assert (headers["x-cookie-gate"], headers["X-Flow-Process-Id"]) == ("s3cret", process_id)
    assert body["webhook_payload"]["hook_data"]["raw_hook_data"] == {"hook_event_name": "Stop"}
    assert (done.returncode, json.loads(done.stdout)) == (2, {"decision": "block"})
    assert done.stderr.splitlines() == ["why", "HEAVY []"]


@pytest.mark.parametrize(
    "args",
    [
        ["start"],
        ["hooks", "report", "--hook-entry-id", "x"],
        ["hooks", "report", "--process-id"],
        ["hooks", "report", "--process-id", "not-a-uuid"],
        ["hooks", "report", "--process-id", str(mint_uuid()), "--help"],
    ],
)
def test_anything_else_goes_to_the_full_cli(args):
    assert process_hook_report.run_from_argv(args) is None
