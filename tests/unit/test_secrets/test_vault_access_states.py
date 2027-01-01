"""What a person sees of a vault's access, state by state: the real 1Password manifest and store over a stand-in ``op``."""
from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace

import pytest

from flow_sdk.builtin.credential_service import prepare_vault
from flow_sdk.core.pending_change import stop_all
from flow_sdk.request_context.calling_process import called_by
from flow_sdk.schema.data_spec.secret_vault_spec import AccessChange, SecretVaultSpec
from flow_sdk.secrets import access
from flow_sdk.secrets.active import VaultSealed, refuse_sealed
from flow_sdk.secrets.errors import StoreAccessDenied
from flow_sdk.tags import on_tag
from flow_sdk.tags.bus import drain

OURS, THEIRS = (SecretVaultSpec(manager="onepassword", config={"vault": v}) for v in ("Ours", "Theirs"))
DISMISSED = "[ERROR] 2026/12/25 10:00:00 authorization prompt dismissed, please try again"
TIMED_OUT = "[ERROR] 2026/12/25 10:00:00 authorization timeout"
NOT_A_MEMBER = '[ERROR] 2026/12/25 10:00:00 "Theirs" isn\'t a vault in this account. Specify the vault with its ID or name.'
OP = r"""#!/bin/sh
cd "$(dirname "$0")"; echo "$1 $$" >> ran
refuse() { echo "$1" >&2; exit 1; }
[ "$1" = --account ] && shift 2
case "$1" in
  whoami) test -f open ;;
  signout) rm -f open ;;
  vault) while [ -f hold ]; do sleep 0.02; done
         [ -s says ] && refuse "$(cat says)"
         touch open ;;
  item) case "$*" in *Theirs*) [ -f member ] || refuse "$(cat not-a-member)" ;; esac; echo '{"value": "s3cret"}' ;;
esac
"""


class Op:
    """The stand-in: ``op / "hold"`` keeps the person being asked, ``op / "says"`` is what an unlock fails with."""

    def __init__(self, folder):
        self.folder = folder
        (folder / "op").write_text(OP)
        (folder / "op").chmod(0o755)
        self.put("ran", "")
        self.put("not-a-member", NOT_A_MEMBER)

    def put(self, name, text="yes"):
        (self.folder / name).write_text(text)

    def drop(self, name):
        (self.folder / name).unlink(missing_ok=True)

    def ran(self, command) -> list[int]:
        """The pids of every ``op <command>`` so far."""
        return [int(line.split()[1]) for line in (self.folder / "ran").read_text().splitlines() if line.startswith(command)]


@pytest.fixture
def op(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")  # never this machine's own ``op``
    monkeypatch.setattr(access, "_known", {})
    yield Op(tmp_path)
    for timer in access._rechecks.values():
        timer.cancel()
    access._rechecks.clear()


@pytest.fixture
def told():
    """``await told()``: how often the app was told since the last time, and that it was told nothing else."""
    heard = []
    off = on_tag(access.CHANGED_TAG, lambda event: heard.append(event.data))

    async def count() -> int:
        await drain()
        assert all(not data for data in heard)
        n = len(heard)
        heard.clear()
        return n

    yield count
    off()


async def _until(done) -> None:
    async with asyncio.timeout(5):
        while not done():
            await asyncio.sleep(0.01)


async def _asking(op):
    """An unlock that waits for the person, and is really running."""
    op.put("hold")
    before = len(op.ran("vault"))
    opening = asyncio.create_task(access.change_access(OURS, AccessChange.OPEN))
    await _until(lambda: len(op.ran("vault")) > before)
    return opening


async def _read(vault):
    return await access.read(vault, ["KEY"])


async def _begin(op, start):
    if start in ("open", "denied"):
        op.put("open")
    if start != "never asked":
        await access.access_of(THEIRS)
    if start == "failed":
        op.put("says", DISMISSED)
        await access.change_access(THEIRS, AccessChange.OPEN)
        op.drop("says")
    if start == "denied":
        with pytest.raises(StoreAccessDenied):
            await _read(THEIRS)


async def _happen(op, event):
    if event in ("locks itself", "is opened elsewhere", "tool removed"):
        {"locks itself": lambda: op.drop("open"), "is opened elsewhere": lambda: op.put("open"), "tool removed": lambda: op.drop("op")}[event]()
    change = {"approve": AccessChange.OPEN, "dismiss": AccessChange.OPEN, "lock": AccessChange.CLOSE, "cancel": AccessChange.CANCEL}.get(event)
    if event == "dismiss":
        op.put("says", DISMISSED)
    return await (access.change_access(THEIRS, change) if change else access.access_of(THEIRS))


@pytest.mark.parametrize(
    ("start", "event", "state", "beside", "times"),
    [
        ("never asked", "ask", "sealed", "", 1),
        ("never asked", "approve", "open", "", 2),
        ("locked", "ask", "sealed", "", 0),
        ("locked", "approve", "open", "", 2),
        ("locked", "dismiss", "sealed", "dismissed", 2),
        ("locked", "lock", "sealed", "", 0),
        ("locked", "cancel", "sealed", "", 0),
        ("locked", "is opened elsewhere", "open", "", 1),
        ("locked", "tool removed", "not_installed", "", 1),
        ("failed", "ask", "sealed", "dismissed", 0),
        ("failed", "cancel", "sealed", "dismissed", 0),
        ("failed", "approve", "open", "", 2),
        ("failed", "dismiss", "sealed", "dismissed", 2),
        ("failed", "is opened elsewhere", "open", "", 1),
        ("failed", "tool removed", "not_installed", "", 1),
        ("open", "ask", "open", "", 0),
        ("open", "cancel", "open", "", 0),
        ("open", "lock", "sealed", "", 1),
        ("open", "locks itself", "sealed", "", 1),
        ("denied", "ask", "open", "denied", 0),
        ("denied", "approve", "open", "", 2),
        ("denied", "lock", "sealed", "", 1),
        ("denied", "locks itself", "sealed", "", 1),
    ],
)
async def test_every_state_after_every_event_and_how_often_the_app_is_told(op, told, start, event, state, beside, times):
    await _begin(op, start)
    await told()
    answer = await _happen(op, event)
    assert (answer.state, "denied" if answer.denied else answer.failure) == (state, beside)
    assert not answer.waiting and answer == access.last_access(THEIRS)
    assert await told() == times


@pytest.mark.parametrize(
    ("says", "state", "failure", "denied"),
    [(DISMISSED, "sealed", "dismissed", False), (TIMED_OUT, "sealed", "timed_out", False), ("[ERROR] no app", "sealed", "other", False), (NOT_A_MEMBER, "open", "", True)],
)
async def test_an_unlock_that_failed_says_why_in_1passwords_own_words(op, says, state, failure, denied):
    if denied:
        op.put("open")  # signed in; this vault is not theirs to read
    op.put("says", says)
    answer = await access.change_access(THEIRS, AccessChange.OPEN)
    assert (answer.state, answer.failure, answer.denied) == (state, failure, denied)


async def test_everyone_sees_the_person_being_asked_and_the_unlock_outlives_the_window_that_asked(op, told):
    await access.access_of(OURS)
    await told()
    window = await _asking(op)
    other = asyncio.create_task(access.change_access(OURS, AccessChange.OPEN))
    assert access.last_access(OURS).waiting and await told() == 1
    with pytest.raises(VaultSealed):
        await refuse_sealed(OURS, "Ours")
    assert not op.ran("item"), "refused before 1Password is asked: it would prompt again"
    window.cancel()
    await asyncio.wait({window})
    assert access.last_access(OURS).waiting
    op.drop("hold")
    answer = await other
    assert (answer.state, answer.waiting, len(op.ran("vault"))) == ("open", False, 1)
    assert await told() == 1


@pytest.mark.parametrize("change", [AccessChange.CANCEL, AccessChange.CLOSE])
@pytest.mark.parametrize(("then", "state", "times"), [("approved", "open", 1), ("dismissed", "sealed", 0)])
async def test_1password_keeps_its_window_after_a_cancel_so_its_answer_still_counts(op, told, change, then, state, times):
    await access.access_of(OURS)
    opening = await _asking(op)
    await told()
    answer = await access.change_access(OURS, change)
    assert (answer.state, answer.waiting, answer.failure) == ("sealed", False, "")
    assert await opening == answer, "whoever asked hears it too"
    assert await told() == 1
    asked = len(op.ran("whoami"))
    if then == "dismissed":
        op.put("says", DISMISSED)
    op.drop("hold")
    await _until(lambda: len(op.ran("whoami")) > asked and access.last_access(OURS).state == state)
    assert not access.last_access(OURS).failure and await told() == times


async def test_an_unlock_after_a_cancel_takes_up_the_window_that_is_still_there(op, told):
    await access.access_of(OURS)
    await _asking(op)
    await access.change_access(OURS, AccessChange.CANCEL)
    again = asyncio.create_task(access.change_access(OURS, AccessChange.OPEN))
    await _until(lambda: access.last_access(OURS).waiting)
    op.drop("hold")
    assert (await again).state == "open" and len(op.ran("vault")) == 1


async def test_the_app_closing_does_not_wait_for_the_person(op, told):
    await access.access_of(OURS)
    opening = await _asking(op)
    [command] = access._asking._tasks.values()
    stop_all()
    answer = await opening
    assert (answer.state, answer.waiting, answer.failure) == ("sealed", False, "")
    await asyncio.wait({command})  # nobody waits for the command: it ends just after the answer
    with pytest.raises(ProcessLookupError):
        os.kill(op.ran("vault")[0], 0)


async def test_the_app_closing_ends_a_request_that_waits_for_the_person(op):
    """Saving a vault looks it up, and 1Password asks before it answers."""
    op.put("hold")
    saving = asyncio.create_task(prepare_vault({"manager": "onepassword", "config": {"vault": "Ours"}}))
    await _until(lambda: op.ran("vault"))
    stop_all()
    async with asyncio.timeout(5):
        with pytest.raises(asyncio.CancelledError):
            await saving
    with pytest.raises(ProcessLookupError):
        os.kill(op.ran("vault")[0], 0)


async def test_one_vault_refused_leaves_the_other_of_the_same_sign_in_alone(op, told):
    op.put("open")
    await access.access_of(OURS)
    await told()
    with pytest.raises(StoreAccessDenied):
        await _read(THEIRS)
    await _read(OURS)
    assert (access.last_access(THEIRS).denied, access.last_access(OURS).denied) == (True, False)
    assert await told() == 1
    op.put("member")
    assert (await _read(THEIRS))["KEY"].get_secret_value() == "s3cret"
    assert not access.last_access(THEIRS).denied and await told() == 1


async def test_sessions_refused_a_value_are_counted_until_it_opens_or_they_end(op, told):
    from flow_sdk.builtin.agentic_process.agentic_process import _release_process_transcript_state

    async def ask(session=""):
        with called_by(session), pytest.raises(VaultSealed):
            await refuse_sealed(OURS, "Ours")
        return access.last_access(OURS).sessions

    assert await ask() == 0, "a screen or a poll waits for nothing"
    await told()
    assert [await ask("a"), await ask("a"), await ask("b")] == [1, 1, 2]
    assert await told() == 2
    _release_process_transcript_state(SimpleNamespace(id="b", _last_broadcast_key=None))
    assert access.last_access(OURS).sessions == 1 and await told() == 1
    access.session_ended("b")
    assert await told() == 0
    assert (await access.change_access(OURS, AccessChange.OPEN)).sessions == 0


async def test_a_flow_command_names_the_session_it_works_for():
    from flow_sdk.request_context.calling_process import calling_process
    from flow_sdk.server.middleware.acting_agent_middleware import PROCESS_HEADER, ActingAgentMiddleware

    seen = []

    async def app(scope, receive, send):
        seen.append(calling_process())

    for headers in ([(PROCESS_HEADER, b"5f0c7a9e-9f0b-4b7e-8b57-2f6d3e1c0a11")], []):
        await ActingAgentMiddleware(app)({"type": "http", "path": "/api/v1/x", "headers": headers}, None, None)
    assert seen == ["5f0c7a9e-9f0b-4b7e-8b57-2f6d3e1c0a11", ""]
