"""The ``flow connect`` worker against a stand-in hub.

A tiny WebSocket server plays the hub's ``/compute-node/{id}/ws`` route: it reads
the worker's hello, answers ``ws_ready_msg`` and then issues the same
``rest_api_msg`` frames the hub's ``UserMachineComputeProvider`` sends. The real
worker executes them on this machine.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
import uuid

import pytest
import websockets

from flow_sdk.compute.user_machine import tunnels
from flow_sdk.compute.user_machine.tunnels import Tunnels
from flow_sdk.compute.user_machine.worker import UserMachineWorker, build_hub_node_ws_url, describe_command


class FakeHub:
    """One accepted worker socket + helpers to talk to it like the hub does."""

    def __init__(self) -> None:
        self.hello: dict | None = None
        self.ws = None
        self.attached = asyncio.Event()
        self._pending: dict[str, asyncio.Future] = {}
        self.cmd_frames: dict[str, list[dict]] = {}
        self.pty_frames: dict[str, list[bytes]] = {}
        self.server = None
        self.port = 0

    async def start(self) -> None:
        self.server = await websockets.serve(self._handler, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self.server:
            self.server.close()
            await self.server.wait_closed()

    async def _handler(self, ws) -> None:
        self.hello = json.loads(await ws.recv())
        self.ws = ws
        await ws.send(json.dumps({"message_type": "ws_ready_msg"}))
        self.attached.set()
        try:
            async for raw in ws:
                frame = json.loads(raw)
                kind = frame.get("message_type")
                if kind == "response_msg":
                    fut = self._pending.pop(frame.get("response_message_id"), None)
                    if fut and not fut.done():
                        if frame.get("error"):
                            fut.set_exception(RuntimeError(frame["error"]))
                        else:
                            fut.set_result(frame.get("content"))
                elif kind == "cmd_status_msg":
                    self.cmd_frames.setdefault(frame["command_message_id"], []).append(frame)
                elif kind == "pty_output_msg":
                    self.pty_frames.setdefault(frame["session_id"], []).append(base64.b64decode(frame["data"]))
        except websockets.ConnectionClosed:
            pass

    async def request(self, sub_path: str, body: dict | None = None, timeout: float = 10.0):
        request_id = uuid.uuid4().hex
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[request_id] = fut
        await self.ws.send(
            json.dumps(
                {
                    "message_type": "rest_api_msg",
                    "message_id": request_id,
                    "action": "compute-node",
                    "sub_path": sub_path,
                    "body": body or {},
                }
            )
        )
        return await asyncio.wait_for(fut, timeout=timeout)

    async def wait_exit(self, command_message_id: str, timeout: float = 10.0) -> tuple[int, str, str]:
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            frames = self.cmd_frames.get(command_message_id, [])
            done = [f for f in frames if f.get("exit_code") is not None]
            if done:
                stdout = "".join(f.get("stdout") or "" for f in frames)
                stderr = "".join(f.get("stderr") or "" for f in frames)
                return int(done[0]["exit_code"]), stdout, stderr
            await asyncio.sleep(0.02)
        raise AssertionError(f"command {command_message_id} did not finish")


async def _connected_worker(tmp_path, on_activity=None, workspace_port=None):
    hub = FakeHub()
    await hub.start()
    worker = UserMachineWorker(
        node_id="node-1",
        machine_id="machine-1",
        ws_url=build_hub_node_ws_url(f"http://127.0.0.1:{hub.port}/api/v1", "node-1"),
        headers={"Authorization": "Bearer test"},
        home_dir=str(tmp_path),
        on_activity=on_activity,
        workspace_port=workspace_port,
    )
    task = asyncio.create_task(worker.run_forever())
    await asyncio.wait_for(hub.attached.wait(), timeout=10)
    return hub, worker, task


async def _stop(hub, worker, task):
    worker.stop_event.set()
    await asyncio.wait_for(task, timeout=10)
    await hub.stop()


def test_ws_url_is_derived_from_the_api_base_url():
    assert build_hub_node_ws_url("https://hub.example/api/v1", "n1") == "wss://hub.example/api/v1/compute-node/n1/ws"
    assert (
        build_hub_node_ws_url("http://localhost:8093/api/v1/", "n1") == "ws://localhost:8093/api/v1/compute-node/n1/ws"
    )


async def test_worker_honors_standard_proxy_discovery(monkeypatch, tmp_path):
    """Restricted sandboxes reach the Hub command channel via HTTPS_PROXY."""
    captured = {}

    class StopAfterConnect:
        async def __aenter__(self):
            captured["entered"] = True
            raise asyncio.CancelledError

        async def __aexit__(self, *args):
            return False

    def fake_connect(*args, **kwargs):
        captured.update(kwargs)
        return StopAfterConnect()

    monkeypatch.setattr(websockets, "connect", fake_connect)
    worker = UserMachineWorker(
        node_id="node-1",
        machine_id="machine-1",
        ws_url="wss://hub.example/api/v1/compute-node/node-1/ws",
        headers={"Authorization": "Bearer test"},
        home_dir=str(tmp_path),
    )

    with pytest.raises(asyncio.CancelledError):
        await worker.run_forever()

    assert captured["entered"] is True
    assert captured["proxy"] is True


async def test_hello_describes_this_machine_and_names_the_node(tmp_path):
    hub, worker, task = await _connected_worker(tmp_path)
    try:
        assert hub.hello["message_type"] == "client_node_ready_msg"
        assert hub.hello["node_id"] == "node-1"
        assert hub.hello["machine_id"] == "machine-1"
        assert hub.hello["home_path"] == str(tmp_path)
        assert hub.hello["cpu_count"] >= 1
    finally:
        await _stop(hub, worker, task)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell semantics")
async def test_run_streams_output_and_exit_code_from_the_home_dir(tmp_path):
    hub, worker, task = await _connected_worker(tmp_path)
    try:
        cmd_id = uuid.uuid4().hex
        ack = await hub.request("run", {"command_message_id": cmd_id, "cmd": "pwd; echo err >&2; exit 3", "env": {}})
        assert ack["started"] is True
        exit_code, stdout, stderr = await hub.wait_exit(cmd_id)
        assert exit_code == 3
        assert stdout.strip() == str(tmp_path.resolve()) or stdout.strip() == str(tmp_path)
        assert stderr.strip() == "err"

        cmd_id = uuid.uuid4().hex
        await hub.request("run", {"command_message_id": cmd_id, "cmd": "echo $FOO", "env": {"FOO": "bar"}})
        assert (await hub.wait_exit(cmd_id))[1].strip() == "bar"
    finally:
        await _stop(hub, worker, task)


async def test_files_round_trip_on_the_real_filesystem(tmp_path):
    hub, worker, task = await _connected_worker(tmp_path)
    try:
        target = str(tmp_path / "sub" / "x.txt")
        assert (await hub.request("exists", {"paths": [target]}))[target] is False
        payload = base64.b64encode(b"hello").decode()
        assert await hub.request("write_files", {"files": [{"path": target, "data": payload}]}) == [target]
        assert (tmp_path / "sub" / "x.txt").read_bytes() == b"hello"
        assert (await hub.request("exists", {"paths": [target]}))[target] is True
        read = await hub.request("read_files", {"paths": [target]})
        assert base64.b64decode(read[target]) == b"hello"
        listing = await hub.request("list_dir", {"paths": [str(tmp_path / "sub")]})
        assert listing[str(tmp_path / "sub")] == [{"name": "x.txt", "remote_path": target, "is_dir": False}]
        await hub.request("create_folders", {"paths": [str(tmp_path / "d1" / "d2")]})
        assert (tmp_path / "d1" / "d2").is_dir()
        await hub.request("delete_files", {"paths": [target, str(tmp_path / "d1")]})
        assert not (tmp_path / "sub" / "x.txt").exists() and not (tmp_path / "d1").exists()
        with pytest.raises(RuntimeError):
            await hub.request("read_files", {"paths": [str(tmp_path / "missing")]})
    finally:
        await _stop(hub, worker, task)


async def test_unknown_requests_are_refused_not_ignored(tmp_path):
    hub, worker, task = await _connected_worker(tmp_path)
    try:
        with pytest.raises(RuntimeError, match="unsupported sub_path"):
            await hub.request("format_disk", {})
    finally:
        await _stop(hub, worker, task)


async def test_a_tunnel_carries_bytes_both_ways_and_says_when_the_service_hung_up(tmp_path):
    async def echo_once(reader, writer):
        writer.write(await reader.read(1024))
        await writer.drain()
        writer.close()

    service = await asyncio.start_server(echo_once, "127.0.0.1", 0)
    port = service.sockets[0].getsockname()[1]
    hub, worker, task = await _connected_worker(tmp_path, workspace_port=port)
    try:
        await hub.request("tunnel_open", {"tunnel_id": "t1", "port": port})
        reading = asyncio.create_task(hub.request("tunnel_read", {"tunnel_id": "t1"}))  # asked before there is any
        sent = bytes(range(256))
        await hub.request("tunnel_write", {"tunnel_id": "t1", "data": base64.b64encode(sent).decode()})
        assert base64.b64decode((await reading)["data"]) == sent
        assert await hub.request("tunnel_read", {"tunnel_id": "t1"}) == {"data": "", "closed": True}
        with pytest.raises(RuntimeError, match="the tunnel is closed"):
            await hub.request("tunnel_read", {"tunnel_id": "t1"})
        service.close()
        with pytest.raises(RuntimeError):
            await hub.request("tunnel_open", {"tunnel_id": "t2", "port": port})
    finally:
        await _stop(hub, worker, task)


async def test_the_hub_is_connected_to_the_flowpad_it_was_given_and_to_nothing_else(monkeypatch):
    dialled = []

    async def dial(host, port, **kwargs):
        dialled.append((host, port))
        return None, None

    monkeypatch.setattr(asyncio, "open_connection", dial)
    for held in (Tunnels(9037), Tunnels(None)):  # None: a machine that serves only the Remote control conversation
        for port in (22, 9007):
            with pytest.raises(PermissionError):
                await held.open({"tunnel_id": "t", "port": port})
    await Tunnels(9037).open({"tunnel_id": "t", "port": 9037})
    assert dialled == [("127.0.0.1", 9037)]


@pytest.fixture
async def deaf():
    """A service that takes connections and never reads: ``(its port, its connections)``."""
    connections: list[asyncio.StreamWriter] = []

    async def taken(reader, writer):
        writer.transport.pause_reading()
        connections.append(writer)

    service = await asyncio.start_server(taken, "127.0.0.1", 0)
    yield service.sockets[0].getsockname()[1], connections
    for writer in connections:
        writer.transport.abort()
    service.close()


async def test_a_quiet_connection_is_kept_until_there_is_no_room_and_the_least_used_goes_first(deaf, monkeypatch):
    """A download the browser paused is as quiet as one left by a hub process that died: its age says nothing."""
    monkeypatch.setattr(tunnels, "MAX_OPEN", 2)
    held = Tunnels(deaf[0])
    for tunnel_id in ("paused", "left behind"):
        await held.open({"tunnel_id": tunnel_id, "port": deaf[0]})
    await held.write({"tunnel_id": "paused", "data": base64.b64encode(b"go on").decode()})

    await held.open({"tunnel_id": "new", "port": deaf[0]})

    assert list(held._open) == ["paused", "new"]
    held.close_all()


async def test_a_connection_closed_with_a_service_that_stopped_reading_is_gone_at_once(deaf):
    held = Tunnels(deaf[0])
    await held.open({"tunnel_id": "t", "port": deaf[0]})
    transport = held._open["t"].writer.transport
    transport.write(b"x" * (32 * 1024 * 1024))
    assert transport.get_write_buffer_size(), "test setup failure: it was all taken"

    await held.close({"tunnel_id": "t"})

    assert transport.get_write_buffer_size() == 0


async def test_a_connection_the_hub_gave_up_on_while_it_was_made_is_not_kept(deaf, monkeypatch):
    held, connect = Tunnels(deaf[0]), asyncio.open_connection

    async def closed_meanwhile(*args, **kwargs):
        stream = await connect(*args, **kwargs)
        await held.close({"tunnel_id": "t"})
        return stream

    monkeypatch.setattr(asyncio, "open_connection", closed_meanwhile)

    await held.open({"tunnel_id": "t", "port": deaf[0]})

    assert not held._open and not held._opening


@pytest.mark.skipif(sys.platform == "win32", reason="PTY is POSIX-only")
async def test_every_hub_command_is_shown_with_its_pty_session_but_never_keystrokes(tmp_path):
    lines: list[str] = []
    hub, worker, task = await _connected_worker(tmp_path, on_activity=lines.append)
    try:
        cmd_id = uuid.uuid4().hex
        await hub.request("run", {"command_message_id": cmd_id, "cmd": "echo hi", "env": {}})
        await hub.wait_exit(cmd_id)
        started = await hub.request("pty_start", {"session_id": "s1", "rows": 24, "cols": 80})
        secret = base64.b64encode(b"hunter2\n").decode()
        await hub.request("pty_input", {"session_id": "s1", "data": secret, "cols": 80, "rows": 24})
        await hub.request("pty_resize", {"session_id": "s1", "cols": 100, "rows": 30})
        await hub.request("pty_close", {"session_id": "s1"})
        await hub.request("set_env", {"name": "TOKEN", "value": "s3cret"})
        with pytest.raises(RuntimeError):
            await hub.request("read_files", {"paths": [str(tmp_path / "missing")]})
    finally:
        await _stop(hub, worker, task)

    assert lines[:2] == [f"run #{cmd_id[:8]}: echo hi", f"run #{cmd_id[:8]} exited 0"]
    assert f"pty_start session s1 (80x24) -> pid {started['pid']}" in lines
    assert "pty_resize session s1 100x30" in lines
    assert "pty_close session s1" in lines
    assert "set_env TOKEN" in lines
    assert any(line.startswith(f"read_files {tmp_path / 'missing'}  FAILED:") for line in lines)
    assert not any("hunter2" in line or "s3cret" in line or "pty_input" in line for line in lines)


def test_flow_auth_arguments_are_never_shown():
    line = describe_command("run", {"command_message_id": "abcdef0123", "cmd": "flow auth set-cookie-gate -- QgEwEs6"})
    assert line == "run #abcdef01: flow auth set-cookie-gate <redacted>"
    chained = describe_command("run", {"command_message_id": "x", "cmd": "flow.exe auth login --key k1; flow start"})
    assert chained == "run #x: flow.exe auth login <redacted>; flow start"
    probe = describe_command(
        "run", {"command_message_id": "y", "cmd": "curl -s -H 'X-Cookie-Gate: QgEwEs6' 'http://127.0.0.1:9007/'"}
    )
    assert probe == "run #y: curl -s -H 'X-Cookie-Gate: <redacted>' 'http://127.0.0.1:9007/'"
    # The PowerShell spelling the hub sends a Windows machine.
    ps_auth = "$PSNativeCommandArgumentPassing = 'Legacy'; & 'flow' 'auth' 'set-cookie-gate' '--' 'QgEwEs6'"
    assert describe_command("run", {"command_message_id": "z", "cmd": ps_auth}) == (
        "run #z: $PSNativeCommandArgumentPassing = 'Legacy'; & 'flow' 'auth' 'set-cookie-gate' <redacted>"
    )
    ps_probe = "& 'curl.exe' '-s' '-H' 'X-Cookie-Gate: QgEwEs6' 'http://127.0.0.1:9007/'"
    assert describe_command("run", {"command_message_id": "w", "cmd": ps_probe}) == (
        "run #w: & 'curl.exe' '-s' '-H' 'X-Cookie-Gate: <redacted>' 'http://127.0.0.1:9007/'"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="PTY is POSIX-only")
async def test_pty_output_streams_back_and_input_is_delivered(tmp_path):
    hub, worker, task = await _connected_worker(tmp_path)
    try:
        started = await hub.request("pty_start", {"session_id": "s1", "rows": 24, "cols": 80})
        assert started["pid"]
        marker = f"marker-{uuid.uuid4().hex[:6]}"
        await hub.request(
            "pty_input",
            {
                "session_id": "s1",
                "data": base64.b64encode(f"echo {marker}\n".encode()).decode(),
                "cols": 80,
                "rows": 24,
            },
        )
        deadline = asyncio.get_running_loop().time() + 10
        while asyncio.get_running_loop().time() < deadline:
            if marker.encode() in b"".join(hub.pty_frames.get("s1", [])):
                break
            await asyncio.sleep(0.05)
        else:
            raise AssertionError("pty output never echoed the marker")
        await hub.request("pty_resize", {"session_id": "s1", "cols": 100, "rows": 30})
        await hub.request("pty_close", {"session_id": "s1"})
    finally:
        await _stop(hub, worker, task)


async def test_shutdown_request_stops_the_worker(tmp_path):
    hub, worker, task = await _connected_worker(tmp_path)
    try:
        assert await hub.request("shutdown", {}) == {"stopping": True}
        await asyncio.wait_for(task, timeout=10)
        assert worker.stop_event.is_set()
    finally:
        await hub.stop()


@pytest.mark.long  # 1.04s
async def test_worker_reconnects_after_the_hub_drops_it(tmp_path):
    hub, worker, task = await _connected_worker(tmp_path)
    try:
        hub.attached.clear()
        await hub.ws.close()
        await asyncio.wait_for(hub.attached.wait(), timeout=10)
        assert hub.hello["node_id"] == "node-1"
        cmd_id = uuid.uuid4().hex
        await hub.request("run", {"command_message_id": cmd_id, "cmd": "echo back", "env": {}})
        assert (await hub.wait_exit(cmd_id))[1].strip() == "back"
    finally:
        await _stop(hub, worker, task)


@pytest.mark.skipif(sys.platform == "win32", reason="PTY is POSIX-only")
async def test_a_terminal_survives_a_dropped_socket_and_is_listed_in_the_next_hello(tmp_path):
    """A socket blip (hub restart, Wi-Fi) must not kill the person's terminals: the
    next hello lists them so the hub re-adopts them, and they still answer."""
    hub, worker, task = await _connected_worker(tmp_path)
    try:
        started = await hub.request("pty_start", {"session_id": "s1", "rows": 24, "cols": 80})
        hub.attached.clear()
        await hub.ws.close()
        await asyncio.wait_for(hub.attached.wait(), timeout=10)
        assert hub.hello["pty_sessions"] == ["s1"]

        marker = f"after-drop-{uuid.uuid4().hex[:6]}"
        await hub.request(
            "pty_input",
            {
                "session_id": "s1",
                "data": base64.b64encode(f"echo {marker}\n".encode()).decode(),
                "cols": 80,
                "rows": 24,
            },
        )
        deadline = asyncio.get_running_loop().time() + 10
        while marker.encode() not in b"".join(hub.pty_frames.get("s1", [])):
            assert asyncio.get_running_loop().time() < deadline, "the re-adopted terminal never answered"
            await asyncio.sleep(0.05)
    finally:
        await _stop(hub, worker, task)
    # Stopping the worker is what ends a terminal.
    deadline = asyncio.get_running_loop().time() + 10
    while _pid_alive(started["pid"]):
        assert asyncio.get_running_loop().time() < deadline, "the terminal outlived the worker"
        await asyncio.sleep(0.05)


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_command_env_puts_flow_on_path():
    from flow_sdk.compute.user_machine.worker import _command_env

    env = _command_env({"X": "1"})
    assert env["X"] == "1"
    assert env["PATH"].split(os.pathsep)[-1] == os.environ.get("PATH", "").split(os.pathsep)[-1]


async def test_a_command_whose_end_is_lost_ends_with_no_exit_code(tmp_path):
    """The last frame says the command ENDED, with no code to give — not a made-up -1,
    which the hub read as 'ran and exited -1'."""
    from types import SimpleNamespace

    hub, worker, task = await _connected_worker(tmp_path)
    sent: list[dict] = []

    async def capture(command_message_id, **fields):
        sent.append(fields)

    async def lost():
        raise RuntimeError("the process handle went away")

    try:
        worker._cmd_status = capture
        await worker._pump("c-lost", SimpleNamespace(stdout=None, stderr=None, wait=lost))
        assert sent == [{"exit_code": None, "ended": True}]
    finally:
        await _stop(hub, worker, task)


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.split_character_output.rules: FAILING? read this tag's rules before
#       decoding a chunk of output by itself
# flowpad:endcapsule tag
async def test_a_character_split_between_two_reads_arrives_whole(tmp_path):
    """A read ends wherever the pipe does, also in the middle of a Hebrew letter."""
    from types import SimpleNamespace

    hub, worker, task = await _connected_worker(tmp_path)
    sent: list[dict] = []

    async def capture(command_message_id, **fields):
        sent.append(fields)

    async def ended():
        return 0

    raw = "שלום".encode()
    chunks = [raw[:3], raw[3:], b""]

    async def read(_):
        return chunks.pop(0)

    try:
        worker._cmd_status = capture
        await worker._pump("c-split", SimpleNamespace(stdout=SimpleNamespace(read=read), stderr=None, wait=ended))
        assert "".join(frame.get("stdout", "") for frame in sent) == "שלום"
    finally:
        await _stop(hub, worker, task)
