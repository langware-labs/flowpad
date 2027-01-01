"""Secured transfer end to end over an in-memory hub: two installs, one database (``flow_sdk/secrets/sealed_transfer.py``).

The fake hub enforces what the real one does (``flowpad/hub/builtin/device_key.py``): an install publishes only its
own key, members read each other's keys only through the conversation, messages are relayed as given and a hub
sender is stamped from the caller — never from the body.
"""
from __future__ import annotations

import copy
import json
import subprocess
from contextlib import contextmanager
from pathlib import Path

import pytest
from dotenv import dotenv_values

from flow_sdk.builtin.credential_service import declare_credential, set_credential_values
from flow_sdk.builtin.project import Project
from flow_sdk.secrets import sealed_transfer as st
from flow_sdk.secrets.sealed import SealedError

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval

SECRET = "abcd efgh SUPERSECRET"
CONV = "conv-1"


class MemoryKeyStore:
    def __init__(self):
        self.data = None

    def load(self):
        return copy.deepcopy(self.data)

    def save(self, data):
        self.data = copy.deepcopy(data)

    def clear(self):
        self.data = None


class FakeHub:
    def __init__(self):
        self.keys: dict[str, dict[str, dict]] = {}
        self.members: dict[str, list[str]] = {CONV: []}
        self.messages: dict[str, list[dict]] = {CONV: []}
        self.caller = ""
        self.wire: list[str] = []  # every body that crossed to the hub

    async def call(self, method, entity_type, entity_id=None, action=None, sub_path=None, *, scope=None, params=None,
                   payload=None, **_):
        self.wire.append(json.dumps(payload or {}))
        et = str(getattr(entity_type, "value", entity_type))
        if et == "user" and action == "device_key":
            assert entity_id == self.caller, "an install publishes only its own key"
            if method == "PUT":
                advert = payload["advert"]
                self.keys.setdefault(self.caller, {})[advert["device_id"]] = advert
                return {"published": advert["device_id"]}
            if method == "GET":
                return list(self.keys.get(self.caller, {}).values())
            if method == "DELETE":
                self.keys.get(self.caller, {}).pop((params or {}).get("device_id"), None)
                return {}
        if et == "conversation" and action == "list_members" and sub_path == "device_keys":
            if self.caller not in self.members[entity_id]:
                from flow_sdk.cloud_client.shared.errors import HubError

                raise HubError(403, "not a member")
            return [{"user_id": u, "devices": list(self.keys.get(u, {}).values())} for u in self.members[entity_id]]
        if et == "conversation" and action == "add_message":
            msg = {"id": f"m{sum(len(v) for v in self.messages.values()) + 1}", "sender_id": self.caller,
                   "sender_name": self.caller.title(), "kind": payload.get("kind"), "text": payload.get("text", ""),
                   "reply_to_id": payload.get("reply_to_id"), "attachment": payload.get("attachment") or [],
                   "created_date": f"2026-10-31T00:00:{sum(len(v) for v in self.messages.values()):02d}+00:00",
                   "metadata": copy.deepcopy(payload.get("metadata") or {})}
            self.messages[entity_id].append(msg)
            return msg
        if et == "conversation" and action == "remove_message":
            self.messages[entity_id] = [m for m in self.messages[entity_id] if m["id"] != payload["flow_message_id"]]
            return {}
        if et == "conversation" and action == "messages":
            return copy.deepcopy(self.messages[entity_id])
        if et == "flow_message" and scope:
            return copy.deepcopy(self.messages[scope[0][1]])
        raise AssertionError(f"unexpected hub call {method} {et} {action} {sub_path}")

    async def try_call(self, *a, **kw):
        return await self.call(*a, **kw)


class Install:
    """One Flowpad install: its user, device id, keychain, state folder and its own project + credential."""

    def __init__(self, hub, user, device, root: Path):
        self.hub, self.user, self.device = hub, user, device
        self.install = device  # the install id; a device that starts over is "<install>.<suffix>"
        self.keys = MemoryKeyStore()
        self.state = root / f"state-{device}"
        self.state.mkdir(parents=True)
        self.project = None
        self.credential = None

    @contextmanager
    def acting(self, monkeypatch):
        self.hub.caller = self.user
        with monkeypatch.context() as m:
            m.setattr(st, "_user_id", lambda: self.user)
            m.setattr(st, "_my_name", lambda: self.user.title())
            m.setattr(st, "_new_device_id", lambda: self.device)
            m.setattr("flow_sdk.instance_settings.runtime.instance_uid", lambda: self.install)
            m.setattr(st, "_state_dir", lambda: self.state)
            previous = st.set_key_store(self.keys)
            try:
                yield self
            finally:
                st.set_key_store(previous)


@pytest.fixture
async def world(home, tmp_path, monkeypatch):
    from flow_sdk.cloud_client.hub_proxy import HubProxy

    hub = FakeHub()
    monkeypatch.setattr(HubProxy, "call", hub.call)
    monkeypatch.setattr(HubProxy, "try_call", hub.try_call)
    monkeypatch.setattr(st, "on_sealed_arrival", lambda *_: None)
    monkeypatch.setattr(st, "receiving_enabled", lambda: True)
    monkeypatch.setattr("flow_sdk.preferences.write_instance_pref", lambda *_a, **_k: True)
    installs = {}
    for user, device in (("alice", "alice-mac"), ("bob", "bob-mac"), ("carol", "carol-1")):
        inst = Install(hub, user, device, tmp_path)
        mount = tmp_path / f"proj-{user}"
        mount.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=mount, check=True)
        inst.project = Project(name=str(mount), fs_storage_mount_path=str(mount))
        await inst.project.save()
        inst.credential = await declare_credential(
            {"name": "acme-gmail", "title": "Acme Gmail", "setup": "manual",
             "vars": {"ACME_GMAIL_ADDRESS": {}, "ACME_GMAIL_APP_PASSWORD": {}, "ACME_KEY_FILE": {"kind": "file"}}},
            project_id=inst.project.id,
        )
        installs[user] = inst
    await set_credential_values(str(installs["alice"].credential.typeid),
                                {"ACME_GMAIL_ADDRESS": "sales@acme.test", "ACME_GMAIL_APP_PASSWORD": SECRET})
    hub.members[CONV] = ["alice", "bob", "carol"]
    return hub, installs


async def publish(inst, monkeypatch):
    with inst.acting(monkeypatch):
        return await st.publish_device_key()


def env_of(inst) -> dict:
    return dict(dotenv_values(Path(inst.project.fs_storage_mount_path) / ".env.local"))


async def share(world, monkeypatch, recipients=("bob",)):
    hub, inst = world
    with inst["alice"].acting(monkeypatch):
        return await st.seal_credential(str(inst["alice"].credential.typeid), CONV, list(recipients))


async def test_alice_shares_and_bob_fills_in_one_click_each(world, monkeypatch):
    hub, inst = world
    for who in ("alice", "bob"):
        await publish(inst[who], monkeypatch)
    sent = await share(world, monkeypatch)
    assert sent["sealed_for"] == ["bob"] and sent["cannot_receive"] == []

    with inst["bob"].acting(monkeypatch):
        cards = await st.incoming(CONV)
        assert [c["state"] for c in cards] == ["pending"]
        assert cards[0]["credential_name"] == "acme-gmail" and SECRET not in json.dumps(cards)
        done = await st.fill(CONV, cards[0]["message_id"], project_id=inst["bob"].project.id)
    assert done["filled"] == ["ACME_GMAIL_ADDRESS", "ACME_GMAIL_APP_PASSWORD"]
    assert env_of(inst["bob"])["ACME_GMAIL_APP_PASSWORD"] == SECRET

    with inst["alice"].acting(monkeypatch):
        status = await st.sent_status(CONV)
    assert status[0]["recipients"] == {"bob": "filled"}
    # every recipient answered: the envelope is gone from the hub
    assert not [m for m in hub.messages[CONV] if m["kind"] == st.SEALED_KIND]
    # nothing that crossed to the hub carries the value or the credential's names
    for leak in (SECRET, "sales@acme.test", "ACME_GMAIL", "acme-gmail"):
        assert not any(leak in body for body in hub.wire), leak


async def test_a_member_without_a_key_gets_no_values(world, monkeypatch):
    hub, inst = world
    await publish(inst["alice"], monkeypatch)
    sent = await share(world, monkeypatch, recipients=("bob",))
    assert sent["sealed_for"] == [] and sent["later"] == ["bob"] and sent["transfer_id"] is None
    assert not [m for m in hub.messages[CONV] if m["kind"] == st.SEALED_KIND]
    assert [m["kind"] for m in hub.messages[CONV]] == [st.PENDING_KIND]  # a promise, no values


async def test_mixed_recipients_seal_only_for_those_with_a_key(world, monkeypatch):
    hub, inst = world
    for who in ("alice", "bob"):
        await publish(inst[who], monkeypatch)
    sent = await share(world, monkeypatch, recipients=("bob", "carol"))
    assert sent["sealed_for"] == ["bob"] and sent["later"] == ["carol"]
    with inst["alice"].acting(monkeypatch):
        assert await st.receivers(CONV) == {"bob": "ok", "carol": "no_key"}


async def test_receiving_off_withdraws_the_key(world, monkeypatch):
    hub, inst = world
    await publish(inst["bob"], monkeypatch)
    assert hub.keys["bob"]
    monkeypatch.setattr(st, "receiving_enabled", lambda: False)
    await publish(inst["bob"], monkeypatch)
    assert hub.keys["bob"] == {}


async def test_decline_writes_nothing_and_tells_the_sender(world, monkeypatch):
    hub, inst = world
    for who in ("alice", "bob"):
        await publish(inst[who], monkeypatch)
    await share(world, monkeypatch)
    with inst["bob"].acting(monkeypatch):
        card = (await st.incoming(CONV))[0]
        await st.decline(CONV, card["message_id"])
        assert [c["state"] for c in await st.incoming(CONV)] == ["declined"]
    assert "ACME_GMAIL_APP_PASSWORD" not in env_of(inst["bob"])
    with inst["alice"].acting(monkeypatch):
        assert (await st.sent_status(CONV))[0]["recipients"] == {"bob": "declined"}
    with inst["bob"].acting(monkeypatch):
        assert await st.incoming(CONV) == []  # answered by everyone: the sender removed the envelope


async def test_a_replayed_envelope_is_not_filled_twice(world, monkeypatch):
    hub, inst = world
    for who in ("alice", "bob"):
        await publish(inst[who], monkeypatch)
    await share(world, monkeypatch)
    replay = copy.deepcopy([m for m in hub.messages[CONV] if m["kind"] == st.SEALED_KIND][0])
    with inst["bob"].acting(monkeypatch):
        await st.fill(CONV, (await st.incoming(CONV))[0]["message_id"], project_id=inst["bob"].project.id)
        replay["id"] = "replayed"
        hub.messages[CONV].append(replay)
        hub.messages[CONV] = [m for m in hub.messages[CONV] if m["kind"] != st.ACK_KIND]  # the hub "forgets" the ack
        with pytest.raises(SealedError) as e:
            await st.fill(CONV, "replayed", project_id=inst["bob"].project.id)
    assert e.value.code == "replayed"


async def test_a_tampered_envelope_is_refused(world, monkeypatch):
    hub, inst = world
    for who in ("alice", "bob"):
        await publish(inst[who], monkeypatch)
    await share(world, monkeypatch)
    msg = [m for m in hub.messages[CONV] if m["kind"] == st.SEALED_KIND][0]
    msg["metadata"][st.SEALED_KIND]["expires_at"] = "2999-01-01T00:00:00+00:00"
    with inst["bob"].acting(monkeypatch):
        card = (await st.incoming(CONV))[0]
        assert card["state"] == "bad_signature"
        with pytest.raises(SealedError):
            await st.fill(CONV, card["message_id"], project_id=inst["bob"].project.id)
    assert "ACME_GMAIL_APP_PASSWORD" not in env_of(inst["bob"])


async def test_another_member_cannot_send_as_the_sender(world, monkeypatch):
    hub, inst = world
    for who in ("alice", "bob", "carol"):
        await publish(inst[who], monkeypatch)
    await set_credential_values(str(inst["carol"].credential.typeid), {"ACME_GMAIL_APP_PASSWORD": "attacker"})
    with inst["carol"].acting(monkeypatch):
        await st.seal_credential(str(inst["carol"].credential.typeid), CONV, ["bob"])
    forged = [m for m in hub.messages[CONV] if m["kind"] == st.SEALED_KIND][-1]
    forged["metadata"][st.SEALED_KIND].update(sender_user_id="alice", sender_device_id="alice-mac")
    with inst["bob"].acting(monkeypatch):
        card = (await st.incoming(CONV))[-1]
    # the hub stamped carol as the sender: alice's device is not among carol's keys, so it never opens
    assert card["state"] in {"unknown_sender", "wrong_sender", "bad_signature"}


async def test_rotation_keeps_in_flight_values_openable_and_new_ones_sealed_to_the_new_key(world, monkeypatch):
    hub, inst = world
    for who in ("alice", "bob"):
        await publish(inst[who], monkeypatch)
    await share(world, monkeypatch)
    old_key = hub.keys["bob"]["bob-mac"]["key_id"]
    with inst["bob"].acting(monkeypatch):
        await st.publish_device_key(rotate=True)
    new_key = hub.keys["bob"]["bob-mac"]["key_id"]
    assert new_key != old_key and hub.keys["bob"]["bob-mac"]["prev_sign_pub"]
    # alice follows the countersigned rotation silently and seals a new share to the new key
    await share(world, monkeypatch)
    envs = [m["metadata"][st.SEALED_KIND] for m in hub.messages[CONV] if m["kind"] == st.SEALED_KIND]
    assert [e["recipients"][0]["key_id"] for e in envs] == [old_key, new_key]
    with inst["bob"].acting(monkeypatch):
        assert [c["state"] for c in await st.incoming(CONV)] == ["pending", "pending"]


async def test_an_unsigned_key_swap_is_not_followed(world, monkeypatch):
    hub, inst = world
    for who in ("alice", "bob"):
        await publish(inst[who], monkeypatch)
    with inst["alice"].acting(monkeypatch):
        await st.member_keys(CONV)  # alice pins bob's key
    inst["bob"].keys.clear()  # the hub (or a reinstall) presents a different key for the same device
    await publish(inst["bob"], monkeypatch)
    sent = await share(world, monkeypatch)
    assert sent["later"] == ["bob"] and sent["sealed_for"] == []


async def test_an_install_that_lost_its_keys_starts_as_a_new_device(world, monkeypatch):
    """A reset keychain must not lock the install out (the hub refuses an unsigned swap of a device's key): the keys
    start over under a NEW device id, the old advert is withdrawn, and members trust the new device on first use."""
    hub, inst = world
    for who in ("alice", "bob"):
        await publish(inst[who], monkeypatch)
    with inst["alice"].acting(monkeypatch):
        await st.member_keys(CONV)  # alice pins bob-mac
    inst["bob"].keys.clear()
    inst["bob"].device = "bob-mac.2"  # what the real minter does: instance id + a fresh suffix
    await publish(inst["bob"], monkeypatch)
    assert sorted(hub.keys["bob"]) == ["bob-mac.2"]  # the old device's advert is gone
    sent = await share(world, monkeypatch)
    assert sent["sealed_for"] == ["bob"]
    with inst["bob"].acting(monkeypatch):
        card = (await st.incoming(CONV))[0]
        await st.fill(CONV, card["message_id"], project_id=inst["bob"].project.id)
    assert env_of(inst["bob"])["ACME_GMAIL_APP_PASSWORD"] == SECRET


async def test_a_keyring_from_before_device_ids_is_published_under_its_new_device(world, monkeypatch):
    """An install upgraded from a keyring without a device id gets one — and publishes under it even though its key
    did not change (the hub held that key under the old id)."""
    hub, inst = world
    await publish(inst["bob"], monkeypatch)
    legacy = inst["bob"].keys.load()
    legacy.pop("device_id")
    inst["bob"].keys.save(legacy)
    inst["bob"].device = "bob-mac.upgraded"
    await publish(inst["bob"], monkeypatch)
    assert sorted(hub.keys["bob"]) == ["bob-mac.upgraded"]
    assert inst["bob"].keys.load()["device_id"] == "bob-mac.upgraded", "the minted id is saved, not re-minted per load"


async def test_values_fill_only_what_the_receivers_credential_declares(world, monkeypatch):
    hub, inst = world
    for who in ("alice", "bob"):
        await publish(inst[who], monkeypatch)
    from flow_sdk.builtin.credential import Credential

    narrow = await declare_credential({"name": "acme-gmail", "setup": "manual", "vars": {"ACME_GMAIL_ADDRESS": {}}},
                                      project_id=inst["bob"].project.id)
    assert isinstance(narrow, Credential)
    await share(world, monkeypatch)
    with inst["bob"].acting(monkeypatch):
        card = (await st.incoming(CONV))[0]
        with pytest.raises(SealedError) as e:
            await st.fill(CONV, card["message_id"], project_id=inst["bob"].project.id)
    assert e.value.code == "undeclared"
    assert "ACME_GMAIL_ADDRESS" not in env_of(inst["bob"])


async def test_a_file_value_that_looks_like_a_path_is_written_literally(world, monkeypatch, tmp_path):
    hub, inst = world
    for who in ("alice", "bob"):
        await publish(inst[who], monkeypatch)
    probe = tmp_path / "private.key"
    probe.write_text("RECEIVER-PRIVATE")
    with inst["alice"].acting(monkeypatch):
        from flow_sdk.builtin.credential_resolver import resolve_project_secrets  # noqa: F401
        monkeypatch.setattr(
            "flow_sdk.builtin.credential_resolver.resolve_project_secrets",
            _fixed_values({"ACME_KEY_FILE": f"@{probe}"}),
        )
        await st.seal_credential(str(inst["alice"].credential.typeid), CONV, ["bob"])
    monkeypatch.undo()
    hub.caller = "bob"
    with inst["bob"].acting(monkeypatch):
        from flow_sdk.cloud_client.hub_proxy import HubProxy
        monkeypatch.setattr(HubProxy, "call", hub.call)
        monkeypatch.setattr(HubProxy, "try_call", hub.try_call)
        card = (await st.incoming(CONV))[0]
        await st.fill(CONV, card["message_id"], project_id=inst["bob"].project.id)
    written = Path(env_of(inst["bob"])["ACME_KEY_FILE"]).read_text()
    assert written == f"@{probe}" and "RECEIVER-PRIVATE" not in written


def _fixed_values(values):
    from pydantic import SecretStr

    async def resolve(*_a, **_k):
        return {k: SecretStr(v) for k, v in values.items()}

    return resolve


async def test_seal_and_fill_refuse_a_worker_or_a_served_app(world):
    from starlette.requests import Request

    from flow_sdk.server.middleware.cookie_gate_middleware import from_flowpad_ui as _from_a_person

    def req(headers):
        return Request({"type": "http", "headers": [(k.encode(), v.encode()) for k, v in headers.items()]})

    assert _from_a_person(req({"referer": "http://localhost:5036/dock/assets/credential-x"}))
    assert not _from_a_person(req({"x-cookie-gate": "secret"}))
    assert not _from_a_person(req({"referer": "http://localhost:9007/api/v1/graph/service_endpoint/e/service/app/"}))


# ── a recipient with no key yet ("installs later") ─────────────────────────


async def share_message(world, monkeypatch):
    """The share itself: Alice's message carrying the credential — the thread root the automatic notes reply to."""
    hub, inst = world
    hub.caller = "alice"
    await hub.call("POST", "conversation", CONV, "add_message",
                   payload={"text": "Eran has shared Acme Gmail", "kind": "user",
                            "attachment": [{"attachment_type": "type_id", "data": str(inst["alice"].credential.typeid)}]})
    return hub.messages[CONV][-1]["id"]


async def test_bob_installs_later_gets_the_secret_and_alice_answers_by_herself(world, monkeypatch):
    hub, inst = world
    await publish(inst["alice"], monkeypatch)
    root = await share_message(world, monkeypatch)
    sent = await share(world, monkeypatch)  # Bob has no key: a promise, no warning
    assert sent["later"] == ["bob"]
    for leak in (SECRET, "ACME_GMAIL", "acme-gmail"):
        assert leak not in json.dumps([m for m in hub.messages[CONV] if m["kind"] == st.PENDING_KIND])

    with inst["bob"].acting(monkeypatch):
        cards = await st.incoming(CONV)
        assert [c["state"] for c in cards] == ["get"]
        await st.get_secret(CONV, cards[0]["transfer_id"])  # publishes Bob's key + asks + note
        assert [c["state"] for c in await st.incoming(CONV)] == ["requested"]
    assert hub.keys["bob"]

    with inst["alice"].acting(monkeypatch):
        assert await st.answer_requests(CONV) == ["bob"]  # automatic, no confirmation
    notes = [m for m in hub.messages[CONV] if m["kind"] == st.NOTE_KIND]
    assert [n["text"] for n in notes] == ["Bob shared public key for secured transfer", "Secured transfer key sent to Bob"]
    assert {n["reply_to_id"] for n in notes} == {root}
    assert not [m for m in hub.messages[CONV] if m["kind"] == st.PENDING_KIND]  # promise kept, withdrawn

    with inst["bob"].acting(monkeypatch):
        card = next(c for c in await st.incoming(CONV) if c["state"] == "pending")
        await st.fill(CONV, card["message_id"], project_id=inst["bob"].project.id)
    assert env_of(inst["bob"])["ACME_GMAIL_APP_PASSWORD"] == SECRET


async def test_a_request_made_while_the_sender_was_offline_is_answered_on_catch_up(world, monkeypatch):
    hub, inst = world
    await publish(inst["alice"], monkeypatch)
    await share_message(world, monkeypatch)
    await share(world, monkeypatch)
    with inst["bob"].acting(monkeypatch):
        await st.get_secret(CONV, (await st.incoming(CONV))[0]["transfer_id"])
    assert not [m for m in hub.messages[CONV] if m["kind"] == st.SEALED_KIND]  # Alice offline: nothing yet
    with inst["alice"].acting(monkeypatch):
        await st.answer_pending()  # the post-sign-in catch-up
    assert [m for m in hub.messages[CONV] if m["kind"] == st.SEALED_KIND]


async def test_requests_that_must_not_be_answered(world, monkeypatch):
    hub, inst = world
    await publish(inst["alice"], monkeypatch)
    await share_message(world, monkeypatch)
    sent = await share(world, monkeypatch, recipients=("bob",))
    tid = next(m for m in hub.messages[CONV] if m["kind"] == st.PENDING_KIND)["metadata"]["transfer_id"]
    # carol is not named by the promise; a forged transfer id is in nobody's pending.json
    await publish(inst["carol"], monkeypatch)
    hub.caller = "carol"
    await hub.call("POST", "conversation", CONV, "add_message", payload={"kind": st.REQUEST_KIND, "metadata": {"transfer_id": tid}})
    await hub.call("POST", "conversation", CONV, "add_message", payload={"kind": st.REQUEST_KIND, "metadata": {"transfer_id": "forged"}})
    with inst["alice"].acting(monkeypatch):
        assert await st.answer_requests(CONV) == []
    assert sent["later"] == ["bob"] and not [m for m in hub.messages[CONV] if m["kind"] == st.SEALED_KIND]
    # Bob asks; answered once; a replayed request after that seals nothing more
    with inst["bob"].acting(monkeypatch):
        await st.get_secret(CONV, tid)
    with inst["alice"].acting(monkeypatch):
        assert await st.answer_requests(CONV) == ["bob"]
        hub.caller = "bob"
        await hub.call("POST", "conversation", CONV, "add_message", payload={"kind": st.REQUEST_KIND, "metadata": {"transfer_id": tid}})
        hub.caller = "alice"
        assert await st.answer_requests(CONV) == []
    assert len([m for m in hub.messages[CONV] if m["kind"] == st.SEALED_KIND]) == 1


async def test_an_expired_promise_is_not_answered_and_shows_expired(world, monkeypatch):
    hub, inst = world
    await publish(inst["alice"], monkeypatch)
    await share_message(world, monkeypatch)
    await share(world, monkeypatch)
    promise = next(m for m in hub.messages[CONV] if m["kind"] == st.PENDING_KIND)
    promise["metadata"]["expires_at"] = "2000-01-01T00:00:00+00:00"
    with inst["bob"].acting(monkeypatch):
        assert [c["state"] for c in await st.incoming(CONV)] == ["expired"]
        with pytest.raises(SealedError) as e:
            await st.get_secret(CONV, promise["metadata"]["transfer_id"])
    assert e.value.code == "expired"


def test_the_hub_only_kinds_never_become_local_rows_and_the_note_does():
    from flow_sdk.builtin.flow_message import FlowMessageKind

    for kind in (st.SEALED_KIND, st.ACK_KIND, st.PENDING_KIND, st.REQUEST_KIND):
        assert FlowMessageKind.hub_only(kind)
    assert not FlowMessageKind.hub_only(st.NOTE_KIND)
    assert FlowMessageKind.sendable(st.NOTE_KIND) is FlowMessageKind.SEALED_NOTE


async def test_two_triggers_at_once_answer_a_request_once(world, monkeypatch):
    """A request and its note arrive as two messages — two concurrent passes must not seal twice."""
    import asyncio

    hub, inst = world
    await publish(inst["alice"], monkeypatch)
    await share_message(world, monkeypatch)
    await share(world, monkeypatch)
    with inst["bob"].acting(monkeypatch):
        await st.get_secret(CONV, (await st.incoming(CONV))[0]["transfer_id"])
    with inst["alice"].acting(monkeypatch):
        await asyncio.gather(st.answer_requests(CONV), st.answer_requests(CONV))
    assert len([m for m in hub.messages[CONV] if m["kind"] == st.SEALED_KIND]) == 1


async def test_a_promise_made_during_an_answer_pass_is_kept(world, monkeypatch):
    """Two promises in two conversations: an answer pass over one must not drop the other's record."""
    hub, inst = world
    hub.members["conv-2"] = ["alice", "bob", "carol"]
    hub.messages["conv-2"] = []
    await publish(inst["alice"], monkeypatch)
    await share_message(world, monkeypatch)
    await share(world, monkeypatch)
    with inst["alice"].acting(monkeypatch):
        await st.seal_credential(str(inst["alice"].credential.typeid), "conv-2", ["bob"])
        await st.answer_requests(CONV)  # nothing asked yet in CONV: both records stay
        assert sorted(p["conversation_id"] for p in st._read_json("pending.json").values()) == [CONV, "conv-2"]


# ── sent → delivered → validated: the receiver's Flowpad tests the values and tells the sender ──


def _write_test(inst, command: str) -> None:
    folder = inst.credential.folder
    (folder / "test.json").write_text(json.dumps({"commands": {"darwin": command, "linux": command, "win32": command}}))


async def _bob_fills(world, monkeypatch) -> dict:
    hub, inst = world
    await set_credential_values(str(inst["alice"].credential.typeid), {"ACME_KEY_FILE": "key-file"})  # every var held
    for who in ("alice", "bob"):
        await publish(inst[who], monkeypatch)
    await share(world, monkeypatch)
    with inst["bob"].acting(monkeypatch):
        card = (await st.incoming(CONV))[0]
        return await st.fill(CONV, card["message_id"], project_id=inst["bob"].project.id)


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ('test "$ACME_GMAIL_APP_PASSWORD" = "abcd efgh SUPERSECRET"', "ok"),
        ('echo "refused $ACME_GMAIL_APP_PASSWORD" >&2; exit 1', "invalid"),
        (None, "untested"),
    ],
)
async def test_a_fill_runs_the_test_and_the_sender_sees_its_state(world, monkeypatch, command, expected):
    hub, inst = world
    if command:
        _write_test(inst["bob"], command)
    done = await _bob_fills(world, monkeypatch)
    assert done["test"] == expected

    with inst["alice"].acting(monkeypatch):
        row = (await st.sent_status(CONV))[0]
    assert row["recipients"] == {"bob": "filled"}
    assert row["tests"]["bob"]["state"] == expected and row["tests"]["bob"]["at"]
    acks =[m["metadata"] for m in hub.messages[CONV] if m["kind"] == st.ACK_KIND]
    assert [a["outcome"] for a in acks] == [st.FILLED, st.VALIDATED]
    # only the state crossed — never the value, the provider's words or a name
    for leak in (SECRET, "refused", "ACME_GMAIL", "acme-gmail"):
        assert not any(leak in body for body in hub.wire), leak


async def test_a_test_that_cannot_run_reports_error_and_keeps_the_values(world, monkeypatch):
    hub, inst = world

    async def boom(*_a, **_k):
        raise RuntimeError("no shell")

    monkeypatch.setattr("flow_sdk.builtin.credential_service.test_credential_spec", boom)
    done = await _bob_fills(world, monkeypatch)
    assert done["test"] == "error"
    assert env_of(inst["bob"])["ACME_GMAIL_APP_PASSWORD"] == SECRET


async def test_an_ack_from_before_tests_reads_as_delivered_and_decline_is_final():
    acks = st._acks([
        {"kind": st.ACK_KIND, "sender_id": "bob", "metadata": {"transfer_id": "t", "outcome": "filled"}},
        {"kind": st.ACK_KIND, "sender_id": "carol", "metadata": {"transfer_id": "t", "outcome": "declined"}},
        {"kind": st.ACK_KIND, "sender_id": "carol", "metadata": {"transfer_id": "t", "outcome": "validated", "test": "ok"}},
        {"kind": st.ACK_KIND, "sender_id": "dan", "metadata": {"transfer_id": "t", "outcome": "validated", "test": "weird"}},
    ])
    assert acks["t"]["bob"]["stage"] == "filled" and "test" not in acks["t"]["bob"]
    assert acks["t"]["carol"]["stage"] == "declined"
    assert acks["t"]["dan"] == {"stage": "validated", "test": "error", "at": ""}


async def test_a_vault_share_reports_delivered_and_validated_per_receiver(world, monkeypatch):
    hub, inst = world
    _write_test(inst["bob"], 'test -n "$ACME_GMAIL_APP_PASSWORD"')
    with inst["alice"].acting(monkeypatch):
        tracked = await st.track_vault_share(str(inst["alice"].credential.typeid), CONV)
        assert tracked["recipients"] == ["bob", "carol"]
        row = (await st.sent_status(CONV))[0]
        assert row["route"] == "vault" and row["recipients"] == {"bob": "pending", "carol": "pending"}

    # bob's Fetch put the values in; his Flowpad tells alice
    await set_credential_values(str(inst["bob"].credential.typeid), {"ACME_GMAIL_ADDRESS": "sales@acme.test",
                                                                     "ACME_GMAIL_APP_PASSWORD": SECRET,
                                                                     "ACME_KEY_FILE": "key-file"})
    with inst["bob"].acting(monkeypatch):
        assert await st.report_fetched(CONV, inst["bob"].credential, inst["bob"].project) == "ok"

    with inst["alice"].acting(monkeypatch):
        row = (await st.sent_status(CONV))[0]
    assert row["recipients"] == {"bob": "filled", "carol": "pending"}
    assert row["tests"]["bob"]["state"] == "ok" and row["expired"] is False
    assert not any("acme-gmail" in body or SECRET in body for body in hub.wire)


async def test_a_conversation_the_hub_does_not_hold_is_never_asked_about(monkeypatch):
    """A private help request lives only here: its card is empty, and the hub -- which would answer
    "not found", raising a warning on every view -- is not asked."""
    from flow_sdk.builtin.conversation import Conversation

    conv = await Conversation(title="private").save()

    async def no_hub(_conversation_id):
        raise AssertionError("asked the hub about a conversation it does not hold")

    monkeypatch.setattr(st, "_hub_messages", no_hub)
    assert await st.state(conv.id) == {"incoming": [], "sent": []}


# ── a typed key (Name + Key in the send form, no credential behind it) ──────


async def send_typed(world, monkeypatch, value=SECRET):
    _, inst = world
    with inst["alice"].acting(monkeypatch):
        return await st.seal_values(CONV, "demo_api_key", value, ["bob"])


async def test_a_typed_key_is_saved_as_a_new_credential_in_the_chosen_project(world, monkeypatch):
    hub, inst = world
    for who in ("alice", "bob"):
        await publish(inst[who], monkeypatch)
    sent = await send_typed(world, monkeypatch)
    assert sent["sealed_for"] == ["bob"] and sent["variables"] == ["DEMO_API_KEY"]
    with inst["bob"].acting(monkeypatch):
        card = (await st.incoming(CONV))[0]
        assert card["typed"] and card["state"] == "pending" and card["credential_name"] == "DEMO_API_KEY"
        done = await st.fill(CONV, card["message_id"], place=str(inst["bob"].project.id))
    assert done["filled"] == ["DEMO_API_KEY"]
    assert env_of(inst["bob"])["DEMO_API_KEY"] == SECRET
    assert not any(SECRET in body for body in hub.wire)


async def test_a_typed_key_asks_before_replacing_a_value_already_there(world, monkeypatch):
    _, inst = world
    for who in ("alice", "bob"):
        await publish(inst[who], monkeypatch)
    place = str(inst["bob"].project.id)
    await send_typed(world, monkeypatch, value="first")
    with inst["bob"].acting(monkeypatch):
        await st.fill(CONV, (await st.incoming(CONV))[0]["message_id"], place=place)
    await send_typed(world, monkeypatch, value="second")
    with inst["bob"].acting(monkeypatch):
        card = next(c for c in await st.incoming(CONV) if c["state"] == "pending")
        with pytest.raises(SealedError) as e:
            await st.fill(CONV, card["message_id"], place=place)
        assert e.value.code == "exists" and env_of(inst["bob"])["DEMO_API_KEY"] == "first"
        await st.fill(CONV, card["message_id"], place=place, replace=True)
    assert env_of(inst["bob"])["DEMO_API_KEY"] == "second"


async def test_a_typed_key_is_never_promised_to_a_member_without_a_key(world, monkeypatch):
    hub, inst = world
    await publish(inst["alice"], monkeypatch)
    sent = await send_typed(world, monkeypatch)
    assert sent["sealed_for"] == [] and sent["no_key"] == ["bob"]
    assert hub.messages[CONV] == []  # nothing posted, nothing kept to answer later
    with pytest.raises(SealedError) as e, inst["alice"].acting(monkeypatch):
        await st.seal_values(CONV, "not a name!", "x", ["bob"])
    assert e.value.code == "bad_name"


async def test_hub_messages_prefers_conversation_messages_route_and_falls_back_on_404(monkeypatch):
    """_hub_messages queries GET conversation/<id>/messages and falls back to flow_message only on 403/404."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy
    from flow_sdk.cloud_client.shared.errors import HubError

    calls: list[tuple] = []

    async def fake_call(method, entity_type, entity_id=None, action=None, sub_path=None, *, scope=None, **_):
        et = str(getattr(entity_type, "value", entity_type))
        calls.append((method, et, entity_id, action, scope))
        if et == "conversation" and action == "messages":
            raise HubError(404, "route absent on older hub")
        if et == "flow_message" and scope == [("conversation", CONV)]:
            return [{"id": "m-fallback", "kind": st.SEALED_KIND}]
        raise AssertionError(f"unexpected call {(method, et, entity_id, action, scope)}")

    monkeypatch.setattr(HubProxy, "call", classmethod(lambda cls, *a, **kw: fake_call(*a, **kw)))
    rows = await st._hub_messages(CONV)
    assert rows == [{"id": "m-fallback", "kind": st.SEALED_KIND}]
    assert [c[1:4] for c in calls] == [("conversation", CONV, "messages"), ("flow_message", None, None)]

    # Transport/server error (0 or 502) must NOT double-call the hub.
    calls.clear()

    async def fake_timeout(method, entity_type, entity_id=None, action=None, sub_path=None, *, scope=None, **_):
        et = str(getattr(entity_type, "value", entity_type))
        calls.append((method, et, entity_id, action, scope))
        raise HubError(0, "ReadTimeout")

    monkeypatch.setattr(HubProxy, "call", classmethod(lambda cls, *a, **kw: fake_timeout(*a, **kw)))
    with pytest.raises(HubError):
        await st._hub_messages(CONV)
    assert len(calls) == 1


async def test_conversation_message_sync_skips_hub_only_sealed_kinds(home, monkeypatch):
    """Catch-up sync must never materialize hub-only sealed_* rows locally and must drop stray copies."""
    from uuid import uuid4

    from flow_sdk.app.actions.flow_message_action import (
        _fetch_conversation_messages,
        _process_single_hub_message,
    )
    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.builtin.flow_message import FlowMessage
    from flow_sdk.cloud_client.hub_proxy import HubProxy

    conv = await Conversation(title="sealed-sync", remote=True).save()
    stray = await FlowMessage(
        id=str(uuid4()),
        conversation_id=conv.id,
        kind=st.SEALED_KIND,
        text="",
        remote=True,
    ).save()
    assert await FlowMessage.get_one({"id": stray.id}) is not None

    # Direct _process_single_hub_message guard skips hub-only kinds and removes any stray row.
    assert await _process_single_hub_message({"id": stray.id, "conversation_id": conv.id, "kind": st.SEALED_KIND}) is None
    assert await FlowMessage.get_one({"id": stray.id}) is None

    ids = {name: str(uuid4()) for name in ("pending", "request", "value", "ack", "note")}
    hub_rows = [
        {"id": ids["pending"], "kind": st.PENDING_KIND, "text": "", "created_date": "2026-12-14T10:00:00+00:00"},
        {"id": ids["request"], "kind": st.REQUEST_KIND, "text": "", "created_date": "2026-12-14T10:00:01+00:00"},
        {"id": ids["value"], "kind": st.SEALED_KIND, "text": "", "created_date": "2026-12-14T10:00:02+00:00"},
        {"id": ids["ack"], "kind": st.ACK_KIND, "text": "", "created_date": "2026-12-14T10:00:03+00:00"},
        {"id": ids["note"], "kind": st.NOTE_KIND, "text": "Bob shared public key", "created_date": "2026-12-14T10:00:04+00:00"},
    ]

    async def fake_hub_call(method, entity_type, entity_id=None, action=None, **_):
        if action == "messages":
            return copy.deepcopy(hub_rows)
        return []

    monkeypatch.setattr(HubProxy, "call", classmethod(lambda cls, *a, **kw: fake_hub_call(*a, **kw)))
    assert await _fetch_conversation_messages(conv.id, f"user-{uuid4()}") is True

    for key in ("pending", "request", "value", "ack"):
        assert await FlowMessage.get_one({"id": ids[key]}) is None
    note = await FlowMessage.get_one({"id": ids["note"]})
    assert note is not None and note.kind == st.NOTE_KIND


@pytest.fixture
def card_reads():
    """The conversations whose card every open window was told to read again."""
    from flow_sdk.tags import on_tag

    heard: list[str] = []
    off = on_tag(st.CHANGED_TAG, lambda event: heard.append(event.target))
    yield heard
    off()


async def test_every_send_and_answer_here_has_the_card_read_again(world, monkeypatch, card_reads):
    hub, inst = world
    for who in ("alice", "bob"):
        await publish(inst[who], monkeypatch)
    here = f"conversation:{CONV}"

    await share(world, monkeypatch)
    assert card_reads == [here]
    card_reads.clear()
    await share(world, monkeypatch, recipients=("carol",))  # no key yet: a promise
    assert card_reads == [here]
    card_reads.clear()

    with inst["bob"].acting(monkeypatch):
        (card,) = await st.incoming(CONV)
        assert card_reads == []  # reading says nothing: it would never end
        await st.decline(CONV, card["message_id"])
    assert card_reads == [here]
    card_reads.clear()

    st.on_message_removed("an-ordinary-message")
    assert card_reads == []
    st.on_message_removed(card["message_id"])  # the sender withdrew it: the hub names the message alone
    assert card_reads == [here]


async def test_the_hub_bridge_has_the_card_read_again_and_leaves_the_conversation_alone(home, monkeypatch, card_reads):
    """A sealed value that arrives, and one this person sent from another of their computers (an UPDATE, no CREATE),
    and one its sender withdraws."""
    from uuid import uuid4

    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.cloud_client.hub_bridge import HubWsBridge

    conv = await Conversation(title="sealed-live", remote=True).save()
    announced: list[str] = []

    async def announce(self, *_a, **_k):
        announced.append(self.id)

    monkeypatch.setattr(Conversation, "notify_updated", announce)
    bridge = HubWsBridge()
    for op, kind in (("create", st.SEALED_KIND), ("update", st.ACK_KIND)):
        fm_id = str(uuid4())
        await bridge._handle_flow_message_op(op, fm_id, {"id": fm_id, "kind": kind, "sender_id": "u-ann"}, conv.id)
        for persist in list(bridge._inbound_persists.values()):
            await persist
    assert card_reads == [f"conversation:{conv.id}"] * 2 and announced == []

    monkeypatch.setitem(st._drawn_from, fm_id, conv.id)  # the card was drawn from it; its sender withdraws it
    await bridge._handle_flow_message_op("delete", fm_id, {"id": fm_id}, conv.id)
    assert card_reads == [f"conversation:{conv.id}"] * 3


async def test_the_signal_reaches_the_page_under_the_name_it_listens_for():
    from flow_sdk.tags.ws_forward import FORWARDED_TAG_PATTERNS

    client = (Path(__file__).parents[3] / "ts_sdk/src/services/credentials-service.ts").read_text(encoding="utf-8")
    assert f"SEALED_CHANGED_TAG = '{st.CHANGED_TAG}'" in client and st.CHANGED_TAG in FORWARDED_TAG_PATTERNS
