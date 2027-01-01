"""Remote control over the worker socket (``compute/user_machine/worker``): the ``rc_*`` requests and the gate.

The real worker serves a stand-in hub (the ``FakeHub`` of ``test_user_machine_worker``) with the real Remote
control store in a temp dir, and a real software passkey answers the machine's challenge. The assistant is the one
seam: a turn here is a short async generator, so no model runs.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from flow_sdk.compute.user_machine import worker as worker_module
from flow_sdk.compute.user_machine.worker import UserMachineWorker, build_hub_node_ws_url, gate
from flow_sdk.core.compute import access_keys, device_keys, hub_node, remote_control_ops
from flow_sdk.core.compute.remote_control_chat import (
    ASSISTANT_NAME,
    GREETING,
    RemoteControlChat,
    assistant_texts,
    told_through,
)
from tests.unit.test_access_key_verify import ORIGIN, RP_ID, Passkey
from tests.unit.test_user_machine_worker import FakeHub

NODE = "compute_node-8c353ca8-8d88-40f9-8958-020255a952ef"
WEB = (ORIGIN, ORIGIN, RP_ID)

PRIVILEGED = (
    "run", "cancel", "exists", "read_files", "write_files", "list_dir", "delete_files", "create_folders",
    "set_env", "pty_start", "pty_input", "pty_resize", "pty_close", "shutdown",
    "tunnel_open", "tunnel_write", "tunnel_read", "tunnel_close",
)  # fmt: skip


class Device:
    """A phone's browser: its own P-256 key, which signs a challenge the way WebCrypto does (raw ``r || s``)."""

    def __init__(self, label: str = "iPhone · Safari") -> None:
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        numbers = self.private_key.public_key().public_numbers()
        self.label = label
        self.jwk = {
            "kty": "EC",
            "crv": "P-256",
            "x": device_keys.b64url(numbers.x.to_bytes(32, "big")),
            "y": device_keys.b64url(numbers.y.to_bytes(32, "big")),
        }
        self.device_id = device_keys.device_id_of(self.jwk)
        self.code = device_keys.code_of(self.jwk)

    def offer(self, request_id: str) -> dict:
        return {"request_id": request_id, "device_id": self.device_id, "public_key": self.jwk, "label": self.label}

    def sign(self, challenge: str) -> str:
        r, s = decode_dss_signature(self.private_key.sign(challenge.encode("utf-8"), ec.ECDSA(hashes.SHA256())))
        return device_keys.b64url(r.to_bytes(32, "big") + s.to_bytes(32, "big"))


def allow_device(store, device: Device) -> None:
    """What happens at the machine: it asks for a device, the device offers itself, the person approves it."""
    request = access_keys.new_device_request(path=store)
    access_keys.offer_device(request["id"], device.device_id, device.jwk, device.label, path=store)
    assert access_keys.approve_device(device.device_id, path=store) is not None


class Machine:
    """A worker attached to a stand-in hub, with its own store, passkey, allowed device, chat and a record of
    what it reported."""

    def __init__(self, tmp_path, *, locked: bool, turn=None, restore=None, greets: bool = False) -> None:
        self.store = tmp_path / "remote_control.json"
        self.passkey = Passkey()
        self.posted: list[tuple[str, str]] = []
        self.reports: list[tuple[bool, int]] = []
        self.events: list[dict] = []
        self.home = tmp_path / "home"
        self.home.mkdir()
        access_keys.set_node(NODE, "@box", locked=locked, path=self.store)
        access_keys.set_machine_access_key(self.passkey.record(), path=self.store)
        self.device = Device()
        allow_device(self.store, self.device)
        self.chat = RemoteControlChat(
            run_turn=turn or echo_turn, post=self._post, restore=restore, unspoken=self._unspoken if greets else None
        )
        self.hub = FakeHub()

    async def _post(self, sender: str, text: str) -> None:
        self.posted.append((sender, text))

    async def _unspoken(self) -> bool:
        return not self.posted

    async def _report(self, before, state) -> None:
        self.reports.append(remote_control_ops.switch(state, access_keys.utc_now()))

    async def start(self) -> None:
        await self.hub.start()
        self.worker = UserMachineWorker(
            node_id="node-1",
            machine_id="machine-1",
            ws_url=build_hub_node_ws_url(f"http://127.0.0.1:{self.hub.port}/api/v1", "node-1"),
            headers={"Authorization": "Bearer test"},
            home_dir=str(self.home),
            remote_control_store=self.store,
            remote_chat=self.chat,
            web_origin=lambda: WEB,
            report_state=self._report,
        )
        sent = self.worker._send

        async def send(frame: dict) -> None:
            if frame.get("message_type") == worker_module.RC_EVENT:
                self.events.append(frame)
            await sent(frame)

        self.worker._send = send
        self.task = asyncio.create_task(self.worker.run_forever())
        await asyncio.wait_for(self.hub.attached.wait(), timeout=10)

    async def stop(self) -> None:
        self.worker.stop_event.set()
        await asyncio.wait_for(self.task, timeout=10)
        await self.hub.stop()

    async def refused(self, sub_path: str, body: dict | None = None) -> str:
        with pytest.raises(RuntimeError) as error:
            await self.hub.request(sub_path, body)
        return str(error.value)

    async def challenge(self, hours: int = 1, device: Device | None = None) -> dict:
        return await self.hub.request("rc_challenge", {"hours": hours, "device_id": (device or self.device).device_id})

    def proof(self, made: dict, *, device: Device | None = None, assertion: dict | None = None, **changed) -> dict:
        """Both proofs of an unlock: the passkey's answer and the device's signature over the same challenge."""
        device = device or self.device
        return {
            "assertion": assertion or self.passkey.answer(made["challenge"]),
            "device_id": device.device_id,
            "device_signature": device.sign(made["challenge"]),
            **changed,
        }

    async def unlock(self, hours: int = 1) -> dict:
        return await self.hub.request("rc_unlock", self.proof(await self.challenge(hours)))


async def echo_turn(text: str):
    yield {"kind": "text", "text": f"you said: {text}"}
    yield {"kind": "done", "ok": True, "text": ""}


@pytest.fixture
async def locked(tmp_path):
    machine = Machine(tmp_path, locked=True)
    await machine.start()
    yield machine
    await machine.stop()


@pytest.fixture
async def unlocked_node(tmp_path):
    machine = Machine(tmp_path, locked=False)
    await machine.start()
    yield machine
    await machine.stop()


# ── the gate, as a rule ──────────────────────────────────────────────────


@pytest.mark.parametrize("sub_path", PRIVILEGED)
@pytest.mark.parametrize("open_now", [True, False])
def test_a_locked_node_refuses_every_privileged_request_open_or_not(sub_path, open_now):
    assert gate(sub_path, locked_node=True, open_now=open_now) == worker_module.ONLY_REMOTE_CONTROL


@pytest.mark.parametrize("sub_path", PRIVILEGED)
@pytest.mark.parametrize("open_now", [True, False])
def test_a_node_that_is_not_locked_serves_them_as_before(sub_path, open_now):
    assert gate(sub_path, locked_node=False, open_now=open_now) is None


@pytest.mark.parametrize("locked_node", [True, False])
def test_the_conversation_needs_the_window_open_on_any_node(locked_node):
    assert gate("rc_message", locked_node=locked_node, open_now=False) == worker_module.LOCKED
    assert gate("rc_message", locked_node=locked_node, open_now=True) is None


@pytest.mark.parametrize("sub_path", sorted(worker_module.RC_ALWAYS))
@pytest.mark.parametrize("locked_node", [True, False])
@pytest.mark.parametrize("open_now", [True, False])
def test_status_unlock_and_lock_are_always_served(sub_path, locked_node, open_now):
    assert gate(sub_path, locked_node=locked_node, open_now=open_now) is None


def test_every_request_the_worker_serves_is_covered_by_the_gate(tmp_path):
    """A request added to the worker and to neither list would be served on a locked node only by accident."""
    served = set(UserMachineWorker(node_id="n", machine_id="m", ws_url="ws://x", headers={})._handlers)
    assert served == set(PRIVILEGED) | worker_module.RC_ALWAYS | {worker_module.RC_MESSAGE}


# ── the gate, on the socket ──────────────────────────────────────────────


async def test_a_locked_node_runs_nothing_the_hub_sends_even_while_open(locked):
    target = locked.home / "written.txt"
    for sub_path, body in (
        ("run", {"command_message_id": "c1", "cmd": f"touch {target}"}),
        ("write_files", {"files": [{"path": str(target), "content_b64": ""}]}),
        ("read_files", {"paths": [str(locked.store)]}),
        ("pty_start", {"session_id": "s1"}),
        ("set_env", {"name": "A", "value": "b"}),
        ("shutdown", {}),
    ):
        assert await locked.refused(sub_path, body) == worker_module.ONLY_REMOTE_CONTROL
    assert (await locked.unlock())["open"] is True
    assert await locked.refused("run", {"command_message_id": "c2", "cmd": f"touch {target}"}) == (
        worker_module.ONLY_REMOTE_CONTROL
    )
    assert not target.exists()
    assert not locked.worker.stop_event.is_set(), "a refused shutdown does not stop the worker"


async def test_a_node_from_flow_connect_still_serves_files(unlocked_node):
    target = unlocked_node.home / "a.txt"
    target.write_text("hello", encoding="utf-8")
    assert await unlocked_node.hub.request("exists", {"paths": [str(target)]}) == {str(target): True}


# ── status, challenge, unlock, lock ──────────────────────────────────────


async def test_status_of_a_locked_machine(locked):
    status = await locked.hub.request("rc_status")
    assert status == {
        "device": "unknown",
        "devices_count": 1,
        "locked_node": True,
        "open": False,
        "open_until": None,
        "hours": None,
        "hours_options": [1, 3, 10, 24],
        "last_off": None,
        "has_key": True,
        "running": False,
        "last_answer": None,
        "pending_question": None,
    }


async def test_a_passkey_answer_to_the_machines_challenge_opens_it_for_the_hours_asked(locked):
    made = await locked.challenge(3)
    assert made["hours"] == 3 and made["rp_id"] == RP_ID and made["origin"] == ORIGIN
    assert made["credential_ids"] == [locked.passkey.record()["credential_id"]]
    status = await locked.hub.request("rc_unlock", locked.proof(made))
    assert status["open"] is True and status["hours"] == 3 and status["device"] == "approved"
    state = access_keys.read_state(locked.store)
    assert access_keys.is_on(state, access_keys.utc_now() + timedelta(hours=2, minutes=59))
    assert not access_keys.is_on(state, access_keys.utc_now() + timedelta(hours=3, seconds=1))
    assert locked.reports == [(True, 1)], "the hub node is told the window opened"


async def test_an_answer_signed_by_another_key_is_refused(locked):
    made = await locked.challenge()
    forged = locked.passkey.answer(made["challenge"], signer=Passkey().private_key)
    assert await locked.refused("rc_unlock", locked.proof(made, assertion=forged)) == remote_control_ops.CHECK_FAILED
    assert (await locked.hub.request("rc_status"))["open"] is False


async def test_a_key_this_machine_never_accepted_is_refused(locked):
    made = await locked.challenge()
    stranger = Passkey().answer(made["challenge"])
    assert await locked.refused("rc_unlock", locked.proof(made, assertion=stranger)) == (
        remote_control_ops.CHECK_FAILED
    )


async def test_an_answer_opens_once(locked):
    made = await locked.challenge()
    proof = locked.proof(made)
    await locked.hub.request("rc_unlock", proof)
    await locked.hub.request("rc_lock")
    assert await locked.refused("rc_unlock", proof) == remote_control_ops.REQUEST_EXPIRED
    assert (await locked.hub.request("rc_status"))["open"] is False


async def test_an_answer_to_a_challenge_the_machine_did_not_make_is_refused(locked):
    await locked.challenge()
    made_up = {"challenge": "A" * 43}
    assert await locked.refused("rc_unlock", locked.proof(made_up)) == remote_control_ops.REQUEST_EXPIRED


async def test_hours_outside_the_options_get_no_challenge(locked):
    assert await locked.refused("rc_challenge", {"hours": 2, "device_id": locked.device.device_id}) == (
        "hours: one of 1, 3, 10, 24"
    )
    assert access_keys.read_state(locked.store)["challenges"] == []


async def test_a_machine_with_no_key_gets_no_challenge(tmp_path):
    machine = Machine(tmp_path, locked=True)
    access_keys.remove(machine.passkey.record()["credential_id"], path=machine.store)
    await machine.start()
    try:
        assert await machine.refused("rc_challenge", {"hours": 1, "device_id": machine.device.device_id}) == (
            remote_control_ops.NO_KEY
        )
    finally:
        await machine.stop()


async def test_the_first_opening_greets_once_in_the_stream_inbox_and_to_the_hub(tmp_path):
    machine = Machine(tmp_path, locked=True, greets=True)
    await machine.start()
    try:
        await machine.unlock()
        line = GREETING.format(machine="box")  # the node's name, without its "@"
        assert machine.posted == [(ASSISTANT_NAME, line)]
        assert [(e["kind"], e["text"], e["message_id"]) for e in machine.events] == [("text", line, "")]
        # A conversation something was said in is not greeted again.
        assert await machine.chat.greet("box") is False
        assert machine.posted == [(ASSISTANT_NAME, line)]
    finally:
        await machine.stop()


async def test_lock_needs_no_fingerprint_and_closes_at_once(locked):
    await locked.unlock()
    status = await locked.hub.request("rc_lock")
    assert status["open"] is False
    assert locked.reports == [(True, 1), (False, 1)]
    assert await locked.refused("rc_message", {"text": "hello"}) == worker_module.LOCKED
    assert status["last_off"] == access_keys.LOCKED


def test_the_status_says_the_time_ended_and_says_nothing_while_open(tmp_path):
    store = tmp_path / "remote_control.json"
    access_keys.set_node("compute_node-n1", "box", locked=True, path=store)
    now = access_keys.utc_now()
    state = access_keys.read_state(store)
    opened = {**state, "open_until": (now + timedelta(hours=1)).isoformat(), "hours": 1, "last_off": None}
    assert remote_control_ops.remote_status(opened, now=now)["last_off"] is None
    ended = {**state, "open_until": None, "hours": 1, "last_off": access_keys.EXPIRED}
    assert remote_control_ops.remote_status(ended, now=now)["last_off"] == access_keys.EXPIRED


# ── devices: only one on the machine's list unlocks from afar ─────────────


async def test_a_device_offer_needs_a_live_request_of_this_machine(locked):
    phone = Device()
    assert await locked.refused("rc_device_offer", phone.offer("made-up")) == "no such device request on this machine"
    assert (await locked.hub.request("rc_status", {"device_id": phone.device_id}))["device"] == "unknown"


async def test_an_offer_only_leaves_the_device_waiting(locked):
    phone = Device("Pixel · Chrome")
    request = access_keys.new_device_request(path=locked.store)
    answer = await locked.hub.request("rc_device_offer", phone.offer(request["id"]))
    assert answer == {"pending": True, "code": phone.code}
    status = await locked.hub.request("rc_status", {"device_id": phone.device_id})
    assert status["device"] == "pending" and status["devices_count"] == 1
    assert await locked.refused("rc_challenge", {"hours": 1, "device_id": phone.device_id}) == (
        remote_control_ops.DEVICE_NOT_APPROVED
    )


async def test_an_offer_whose_device_id_is_not_the_keys_is_refused(locked):
    phone, other = Device(), Device()
    request = access_keys.new_device_request(path=locked.store)
    forged = {**phone.offer(request["id"]), "device_id": other.device_id}
    assert await locked.refused("rc_device_offer", forged) == "device_id is not this key's"
    not_a_key = {**phone.offer(request["id"]), "public_key": {"kty": "EC", "crv": "P-256", "x": "AA", "y": "AA"}}
    assert await locked.refused("rc_device_offer", not_a_key) == "public_key: a P-256 public key (JWK)"
    assert access_keys.read_state(locked.store)["devices"].keys() == {locked.device.device_id}


async def test_nothing_on_the_socket_can_approve_a_device(locked):
    """Approving is the machine's own action: the worker serves no request that does it, by any name."""
    phone = Device()
    request = access_keys.new_device_request(path=locked.store)
    await locked.hub.request("rc_device_offer", phone.offer(request["id"]))
    for sub_path in ("rc_device_approve", "device-approve", "device_approve", "rc_device_allow", "rc_devices"):
        assert sub_path not in locked.worker._handlers
        await locked.refused(sub_path, {"device_id": phone.device_id, "state": "approved"})
    again = {**phone.offer(request["id"]), "state": "approved", "added_at": "2026-01-01T00:00:00+00:00"}
    assert (await locked.hub.request("rc_device_offer", again))["pending"] is True
    assert access_keys.read_state(locked.store)["devices"][phone.device_id]["state"] == "pending"
    assert not [name for name in locked.worker._handlers if "device" in name and name != "rc_device_offer"]


async def test_a_device_approved_at_the_machine_unlocks(locked):
    phone = Device()
    request = access_keys.new_device_request(path=locked.store)
    await locked.hub.request("rc_device_offer", phone.offer(request["id"]))
    assert access_keys.approve_device(phone.device_id, path=locked.store) is not None
    made = await locked.challenge(1, device=phone)
    status = await locked.hub.request("rc_unlock", locked.proof(made, device=phone))
    assert status["open"] is True and status["device"] == "approved" and status["devices_count"] == 2


async def test_a_challenge_is_refused_for_a_device_that_is_unknown_or_names_none(locked):
    assert await locked.refused("rc_challenge", {"hours": 1, "device_id": Device().device_id}) == (
        remote_control_ops.DEVICE_NOT_APPROVED
    )
    assert await locked.refused("rc_challenge", {"hours": 1}) == remote_control_ops.DEVICE_NOT_APPROVED
    assert access_keys.read_state(locked.store)["challenges"] == []


async def test_an_unlock_without_the_devices_signature_is_refused(locked):
    made = await locked.challenge()
    for changed in ({"device_signature": None}, {"device_signature": ""}, {"device_signature": "AAAA"}):
        assert await locked.refused("rc_unlock", locked.proof(made, **changed)) == remote_control_ops.CHECK_FAILED
    assert (await locked.hub.request("rc_status"))["open"] is False
    assert (await locked.hub.request("rc_unlock", locked.proof(made)))["open"] is True, "the challenge was not used up"


async def test_an_unlock_signed_by_another_device_is_refused(locked):
    stranger = Device()
    made = await locked.challenge()
    forged = locked.proof(made, device_signature=stranger.sign(made["challenge"]))
    assert await locked.refused("rc_unlock", forged) == remote_control_ops.CHECK_FAILED
    assert await locked.refused("rc_unlock", locked.proof(made, device=stranger)) == (
        remote_control_ops.DEVICE_NOT_APPROVED
    )
    assert await locked.refused("rc_unlock", {"assertion": locked.passkey.answer(made["challenge"])}) == (
        remote_control_ops.DEVICE_NOT_APPROVED
    )


async def test_a_challenge_made_for_one_device_is_not_another_devices(locked):
    second = Device()
    allow_device(locked.store, second)
    made = await locked.challenge()
    assert await locked.refused("rc_unlock", locked.proof(made, device=second)) == remote_control_ops.CHECK_FAILED
    assert (await locked.hub.request("rc_unlock", locked.proof(made)))["open"] is True


async def test_a_signature_over_another_challenge_is_refused(locked):
    first = await locked.challenge()
    second = await locked.challenge()
    mixed = locked.proof(second, device_signature=locked.device.sign(first["challenge"]))
    assert await locked.refused("rc_unlock", mixed) == remote_control_ops.CHECK_FAILED


async def test_the_machines_own_turn_on_needs_no_device(locked):
    """At the machine the person is present: the local confirm opens with the passkey alone."""
    access_keys.remove_device(locked.device.device_id, path=locked.store)
    now = access_keys.utc_now()
    made = remote_control_ops.challenge(1, web=WEB, now=now, path=locked.store)
    state = access_keys.read_state(locked.store)
    _, after = remote_control_ops.unlock(
        locked.passkey.answer(made["challenge"]), state, web=WEB, now=now, path=locked.store
    )
    assert access_keys.is_on(after, now)
    assert await locked.refused("rc_challenge", {"hours": 1, "device_id": locked.device.device_id}) == (
        remote_control_ops.DEVICE_NOT_APPROVED
    ), "with no device on the list nothing unlocks from afar"


async def test_a_challenge_made_at_the_machine_is_not_answered_from_afar(locked):
    now = access_keys.utc_now()
    made = remote_control_ops.challenge(1, web=WEB, now=now, path=locked.store)
    assert await locked.refused("rc_unlock", locked.proof(made)) == remote_control_ops.CHECK_FAILED
    assert (await locked.hub.request("rc_status"))["open"] is False


async def test_removing_the_last_device_closes_the_window(locked):
    await locked.unlock()
    after = access_keys.remove_device(locked.device.device_id, path=locked.store)
    assert after["open_until"] is None and after["last_off"] == access_keys.LOCKED
    status = await locked.hub.request("rc_status", {"device_id": locked.device.device_id})
    assert status["open"] is False and status["device"] == "unknown" and status["devices_count"] == 0
    assert await locked.refused("rc_message", {"text": "hello"}) == worker_module.LOCKED


# ── the conversation ─────────────────────────────────────────────────────


async def test_a_message_is_refused_while_locked_and_nothing_runs(locked):
    assert await locked.refused("rc_message", {"text": "run the tests"}) == worker_module.LOCKED
    assert locked.posted == [] and locked.events == []


async def test_a_message_runs_a_turn_streams_it_and_lands_in_the_stream_inbox(locked):
    await locked.unlock()
    answer = await locked.hub.request("rc_message", {"message_id": "m1", "text": "hello"})
    assert answer == {
        "message_id": "m1",
        "ok": True,
        "answer": "you said: hello",
        "detail": "",
        "pending_question": None,
    }
    assert [(e["message_id"], e["kind"], e.get("text")) for e in locked.events] == [
        ("m1", "text", "you said: hello"),
        ("m1", "done", ""),
    ]
    assert [text for _, text in locked.posted] == ["hello", "you said: hello"]
    assert locked.posted[0][0].endswith("· from phone") and locked.posted[1][0] == "Flowpad Assistant"
    assert (await locked.hub.request("rc_status"))["last_answer"] == "you said: hello"


async def test_a_question_ends_the_turn_and_waits_for_the_next_message(tmp_path):
    async def asking(text: str):
        if text == "run the tests":
            yield {"kind": "question", "text": "Which tests?", "options": ["Unit", "All"]}
            yield {"kind": "done", "ok": True, "text": ""}
        else:
            yield {"kind": "text", "text": f"running {text} tests"}
            yield {"kind": "done", "ok": True, "text": ""}

    machine = Machine(tmp_path, locked=True, turn=asking)
    await machine.start()
    try:
        await machine.unlock()
        first = await machine.hub.request("rc_message", {"text": "run the tests"})
        assert first["pending_question"] == {"text": "Which tests?", "options": ["Unit", "All"]}
        assert (await machine.hub.request("rc_status"))["pending_question"] == first["pending_question"]
        second = await machine.hub.request("rc_message", {"text": "All"})
        assert second["answer"] == "running All tests" and second["pending_question"] is None
        assert [text for _, text in machine.posted] == [
            "run the tests", "Which tests? (Unit / All)", "All", "running All tests",
        ]  # fmt: skip
    finally:
        await machine.stop()


async def test_a_running_job_finishes_after_the_window_closes_and_the_socket_drops(tmp_path):
    """The assistant runs apart from the connection: locking and a dropped socket end neither the turn nor its
    answer, and the next connection reads it."""
    release = asyncio.Event()
    started = asyncio.Event()

    async def slow(text: str):
        started.set()
        await release.wait()
        yield {"kind": "text", "text": "2 tests fail"}
        yield {"kind": "done", "ok": True, "text": ""}

    machine = Machine(tmp_path, locked=True, turn=slow)
    await machine.start()
    try:
        await machine.unlock()
        accepted = await machine.hub.request("rc_message", {"message_id": "m1", "text": "run the tests", "wait": False})
        assert accepted == {"accepted": True, "message_id": "m1"}
        await asyncio.wait_for(started.wait(), timeout=5)
        assert (await machine.hub.request("rc_status"))["running"] is True
        assert "still working" in await machine.refused("rc_message", {"text": "another"})
        await machine.hub.request("rc_lock")
        machine.hub.attached.clear()
        await machine.hub.ws.close()  # the socket drops; the worker dials again
        await asyncio.wait_for(machine.hub.attached.wait(), timeout=10)
        assert (await machine.hub.request("rc_status"))["running"] is True
        release.set()
        for _ in range(200):
            status = await machine.hub.request("rc_status")
            if not status["running"]:
                break
            await asyncio.sleep(0.01)
        assert status["running"] is False and status["last_answer"] == "2 tests fail"
        assert status["open"] is False, "the window stayed closed: the job finished without it"
        assert ("Flowpad Assistant", "2 tests fail") in machine.posted
    finally:
        release.set()
        await machine.stop()


async def test_a_turn_that_breaks_is_told_not_raised(tmp_path):
    async def broken(text: str):
        raise RuntimeError("no worker installed")
        yield  # pragma: no cover

    machine = Machine(tmp_path, locked=True, turn=broken)
    await machine.start()
    try:
        await machine.unlock()
        answer = await machine.hub.request("rc_message", {"text": "hello"})
        assert answer["ok"] is False and "no worker installed" in answer["detail"]
        assert machine.events[-1]["kind"] == "error"
    finally:
        await machine.stop()


# ── the session outlives its turn, and the app ───────────────────────────


async def _until_idle(machine) -> dict:
    for _ in range(300):
        status = await machine.hub.request("rc_status")
        if not status["running"]:
            return status
        await asyncio.sleep(0.01)
    return status


async def test_what_the_session_says_after_its_turn_is_told_and_written(tmp_path):
    """An assistant that left work in the background ends its turn and reports later, by itself: the report is
    told and written like any answer, and the machine reads as working until the session is done."""
    finished = asyncio.Event()

    async def backgrounding(text: str):
        yield {"kind": "text", "text": "started"}
        yield {"kind": "done", "ok": True, "text": ""}
        await finished.wait()  # the session's own later turn: nobody sent it
        yield {"kind": "text", "text": "it printed slept-ok"}

    machine = Machine(tmp_path, locked=True, turn=backgrounding)
    await machine.start()
    try:
        await machine.unlock()
        answer = await machine.hub.request("rc_message", {"message_id": "m1", "text": "run it in the background"})
        assert answer["answer"] == "started", "the turn's answer does not wait for the background work"
        status = await machine.hub.request("rc_status")
        assert status["running"] is True and status["last_answer"] == "started"
        finished.set()
        status = await _until_idle(machine)
        assert status["running"] is False and status["last_answer"] == "it printed slept-ok"
        assert [(e["message_id"], e["kind"], e.get("text"), e.get("late")) for e in machine.events] == [
            ("m1", "text", "started", None),
            ("m1", "done", "", None),
            ("m1", "text", "it printed slept-ok", True),
        ]
        assert machine.posted[-1] == ("Flowpad Assistant", "it printed slept-ok")
    finally:
        finished.set()
        await machine.stop()


async def test_a_new_message_takes_over_a_session_that_is_only_followed(tmp_path):
    never = asyncio.Event()

    async def watching(text: str):
        yield {"kind": "text", "text": f"on it: {text}"}
        yield {"kind": "done", "ok": True, "text": ""}
        await never.wait()  # a watcher that never ends

    machine = Machine(tmp_path, locked=True, turn=watching)
    await machine.start()
    try:
        await machine.unlock()
        await machine.hub.request("rc_message", {"text": "start the dev server"})
        assert (await machine.hub.request("rc_status"))["running"] is True
        second = await machine.hub.request("rc_message", {"text": "and the tests"})
        assert second["ok"] is True and second["answer"] == "on it: and the tests"
    finally:
        never.set()
        await machine.stop()


async def test_after_a_restart_the_status_is_read_back_and_a_working_session_is_followed(tmp_path):
    finished = asyncio.Event()

    async def still_working():
        await finished.wait()
        yield {"kind": "text", "text": "2 tests fail"}

    async def read_back() -> dict:
        return {
            "last_answer": "running all tests",
            "pending_question": {"text": "Which tests?", "options": ["Unit", "All"]},
            "follow": still_working(),
        }

    machine = Machine(tmp_path, locked=True, restore=read_back)
    await machine.start()
    try:
        status = await machine.hub.request("rc_status")
        assert status["running"] is True and status["last_answer"] == "running all tests"
        assert status["pending_question"] == {"text": "Which tests?", "options": ["Unit", "All"]}
        finished.set()
        status = await _until_idle(machine)
        assert status["running"] is False and status["last_answer"] == "2 tests fail"
        assert [(e["message_id"], e["text"], e["late"]) for e in machine.events] == [("", "2 tests fail", True)]
        assert machine.posted == [("Flowpad Assistant", "2 tests fail")]
    finally:
        finished.set()
        await machine.stop()


async def test_a_restart_with_nothing_to_read_back_is_an_idle_chat(tmp_path):
    async def nothing() -> dict:
        return {}

    machine = Machine(tmp_path, locked=True, restore=nothing)
    await machine.start()
    try:
        status = await machine.hub.request("rc_status")
        assert (status["running"], status["last_answer"], status["pending_question"]) == (False, None, None)
    finally:
        await machine.stop()


class _Entry:
    def __init__(self, kind: str, text: str = "") -> None:
        self.kind, self.text = kind, text


def test_only_the_assistants_messages_are_read_from_a_transcript():
    entries = [_Entry("user_message", "hi"), _Entry("assistant_message", " started "), _Entry("tool_use"),
               _Entry("assistant_message", ""), _Entry("assistant_message", "done")]  # fmt: skip
    assert assistant_texts(entries) == [(1, "started"), (4, "done")]


def test_reading_resumes_just_past_the_last_answer_the_stream_inbox_has():
    texts = [(1, "started"), (4, "started"), (7, "it printed slept-ok")]
    assert told_through(texts, 9, "started") == 5, "the newest entry with that answer; what follows is still told"
    assert told_through(texts, 9, "it printed slept-ok") == 8
    assert told_through(texts, 9, "an answer the transcript does not hold") == 9
    assert told_through(texts, 9, None) == 9


# ── the store flag and the node's creation config ────────────────────────


def test_only_remote_control_setup_marks_the_node_locked(tmp_path):
    store = tmp_path / "remote_control.json"
    assert access_keys.is_locked_node(access_keys.read_state(store)) is False
    access_keys.set_node(NODE, "@box", path=store)
    assert access_keys.is_locked_node(access_keys.read_state(store)) is False
    access_keys.set_node(NODE, "@box", locked=True, path=store)
    assert access_keys.is_locked_node(access_keys.read_state(store)) is True
    access_keys.set_node(NODE, "@box", path=store)
    assert access_keys.is_locked_node(access_keys.read_state(store)) is True, "locked is never cleared"


def test_a_locked_flag_that_is_not_true_reads_as_not_locked(tmp_path):
    store = tmp_path / "remote_control.json"
    store.write_text('{"locked": "yes", "node_typeid": "%s"}' % NODE, encoding="utf-8")
    assert access_keys.is_locked_node(access_keys.read_state(store)) is False


class RecordingHub:
    """``HubProxy.call``'s shape over an in-memory node list."""

    def __init__(self) -> None:
        self.nodes: list[dict] = []
        self.created: list[dict] = []

    async def call(self, method, entity_type, entity_id=None, action=None, sub_path=None, *, payload=None):
        if method == "GET":
            return list(self.nodes)
        if action == "ops":
            return entity_id
        node = {"id": f"node-{len(self.nodes) + 1}", **payload}
        node["node_provider_id"] = node["id"]
        self.nodes.append(node)
        self.created.append(payload)
        return node


async def test_remote_control_creates_its_node_locked_and_flow_connect_does_not():
    hub = RecordingHub()
    await hub_node.ensure_node_strict("machine-a", 9007, hub=hub, locked=True)
    assert hub.created[0]["node_config"][hub_node.LOCKED_KEY] is True
    await hub_node.create_node("machine-b", "@b", 9007, hub=hub)
    assert hub_node.LOCKED_KEY not in hub.created[1]["node_config"]


async def test_a_reused_node_keeps_its_config():
    hub = RecordingHub()
    await hub_node.create_node("machine-a", "@a", 9007, hub=hub)
    node = await hub_node.ensure_node_strict("machine-a", 9007, hub=hub, locked=True)
    assert hub_node.LOCKED_KEY not in node["node_config"] and len(hub.created) == 1
