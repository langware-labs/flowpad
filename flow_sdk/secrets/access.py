"""A vault's access on this machine — the one door to its state.

    access = await access_of(vault)                          # asks the manager; never prompts
    access = await change_access(vault, AccessChange.OPEN)   # its sign-in; the person may be asked
    await change_access(vault, AccessChange.CANCEL)          # stop waiting for them
    last_access(vault)                                       # the last answer, None before one; runs nothing

HOW a manager answers is its store's own (``SecretStore.access`` / ``open`` / ``close``). This module keeps the
last answer and says :data:`CHANGED_TAG` when one differs, so every surface shows the same state whoever changed
it. An answer is the SIGN-IN's, not the vault's: vaults whose ``status`` is the same command share it. It belongs
to this process: a manager can grant its sign-in per process session.

Beside the state it keeps what a person needs to see of a sign-in (``VaultAccessSpec``): an open that runs, why the
last one failed, how many sessions were refused a value while it was sealed. One fact is the vault's alone: that
this account may not read it (:func:`read`).

A manager of a cloud (``cloud_provider``) has no sign-in of its own: opening and sealing its vaults signs the cloud's
command line in and out (``core.cloud_drivers``), and both say so together.

A manager that seals itself (``idle_seconds``) tells nobody. Its sign-in is asked again ONCE that time has passed
since it was last used — never on a poll: asking may count as a use, and would hold it open.
"""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Iterator, Optional

from pydantic import SecretStr

from flow_sdk.core import cloud_drivers
from flow_sdk.core.pending_change import PendingChanges, ends_with_app
from flow_sdk.request_context.calling_process import calling_process
from flow_sdk.request_context.detached import create_detached_task, detached_context
from flow_sdk.schema.data_spec.secret_vault_spec import AccessChange, OpenFailure, VaultAccess, VaultAccessSpec
from flow_sdk.secrets import managers
from flow_sdk.secrets.errors import StoreAccessDenied

logger = logging.getLogger(__name__)

#: A vault's access, or which vaults there are and which is in use, changed here: read them again.
CHANGED_TAG = "secrets.changed"
#: Past the manager's own idle time, so the one question finds the vault already sealed.
_IDLE_MARGIN_S = 15.0

_FINE = (OpenFailure.NONE, "")


@dataclass
class _SignIn:
    """What is known of one sign-in."""

    #: One of its vaults, to ask it through.
    vault: Any
    #: Its manager's last answer.
    answer: Optional[VaultAccessSpec] = None
    #: Why the last open did not work, and the manager's words for it.
    failed: tuple[OpenFailure, str] = _FINE
    #: The sessions refused a value since it was last open.
    refused: set[str] = field(default_factory=set)
    #: Its vaults this account may not read (:func:`_place`).
    denied: set[str] = field(default_factory=set)


_known: dict[tuple[str, str], _SignIn] = {}
_rechecks: dict[tuple[str, str], asyncio.TimerHandle] = {}
#: The open that runs for a sign-in: the person is being asked.
_opening = PendingChanges()
#: The question itself, per vault, in the manager's own app (:func:`_ask_person`).
_asking = PendingChanges()


def announce_changed() -> None:
    """Tell the app to read the vaults again. Names nothing but the subject."""
    from flow_sdk.tags import emit_tag, target_of  # noqa: PLC0415

    emit_tag(CHANGED_TAG, target_of("secret_manager", "vaults"), {})


def last_access(vault: Any) -> Optional[VaultAccessSpec]:
    """The last answer for ``vault`` with what is known beside it; None when it was never asked here. Runs nothing."""
    key, cloud_name = _sign_in(vault), cloud_of(vault)
    cloud = cloud_drivers.last_access(cloud_name)
    waiting = cloud.waiting if cloud is not None else _opening.running(key)
    known = _known.get(key) or _SignIn(vault)
    if known.answer is None and not waiting:
        return None
    answer = known.answer or VaultAccessSpec(state=VaultAccess.UNKNOWN)
    failure, why = known.failed
    if answer.can_open and (error := cloud_drivers.why_not_signed_in(cloud_name)):
        failure, why = OpenFailure.OTHER, error
    return answer.model_copy(
        update={
            "waiting": waiting,
            "failure": failure,
            "detail": why or answer.detail,
            "denied": _place(vault) in known.denied,
            "account": cloud.account if cloud is not None else "",
            "sessions": len(known.refused),
        }
    )


async def access_of(vault: Any) -> VaultAccessSpec:
    """Is ``vault`` open on this machine? Asks its manager, which never prompts for this."""
    try:
        store = managers.store_for(vault)
    except managers.UnknownSecretManager:
        return _keep(vault, VaultAccessSpec(state=VaultAccess.NOT_INSTALLED))
    return _keep(vault, await store.access())


async def change_access(vault: Any, change: AccessChange) -> VaultAccessSpec:
    """Open ``vault`` (its manager may ask the person, in its own app or browser), seal it, or stop waiting for an
    open that runs, and answer the state after. One open runs per sign-in: asking again joins it, and it goes on when
    whoever asked is gone."""
    if cloud := cloud_of(vault):
        if _of(vault).answer is None:  # known, so it is asked again with the rest
            await access_of(vault)
        await cloud_drivers.change_access(cloud, _AS_CLOUD[change])
        return last_access(vault)
    store, key = managers.store_for(vault), _sign_in(vault)
    if change == AccessChange.OPEN:
        with _telling(vault):
            opening = _opening.begin(key, lambda: _ask_person(vault, store), done=lambda answer: _opened(vault, answer))
            _of(vault).failed = _FINE
        await _opening.join(opening)
        return last_access(vault) or await access_of(vault)
    await _opening.cancel(key)
    return _keep(vault, await store.close()) if change == AccessChange.CLOSE else await access_of(vault)


async def _ask_person(vault: Any, store: Any) -> Optional[VaultAccessSpec]:
    """Open ``vault`` through its manager's own app. The app cannot be told to take its question back, so the command
    goes on when nobody waits here any more: an approval still counts, and the next open takes the same question up."""

    def answered(answer: Optional[VaultAccessSpec]) -> None:
        if answer is not None and not _opening.running(_sign_in(vault)):
            create_detached_task(_ask_again(vault))

    return await _asking.join(_asking.begin((_sign_in(vault), _place(vault)), store.open, done=answered))


#: What a change of a vault's access is to the cloud it is read with.
_AS_CLOUD = {
    AccessChange.OPEN: cloud_drivers.AccessChange.LOGIN,
    AccessChange.CLOSE: cloud_drivers.AccessChange.LOGOUT,
    AccessChange.CANCEL: cloud_drivers.AccessChange.CANCEL,
}


def cloud_changed(cloud: str) -> None:
    """``cloud``'s sign-in shows something else: so do the vaults read with it."""
    if _read_with(cloud):
        announce_changed()


async def ask_cloud_again(cloud: str) -> None:
    """``cloud`` was signed in or out: every vault read with it is asked again."""
    await asyncio.gather(*(access_of(vault) for vault in _read_with(cloud)))


def _read_with(cloud: str) -> list[Any]:
    """The vaults known here that ``cloud``'s sign-in opens, one per sign-in."""
    return [one.vault for one in _known.values() if cloud_of(one.vault) == cloud]


@asynccontextmanager
async def using(target: Any) -> AsyncIterator[None]:
    """Around a command that can sign in, or find nobody signed in: the state is asked again after, however it
    ended. It may ask the person, so it ends with the app. ``target`` is the vault it works on, or a manager's name
    for every sign-in of it known here."""
    try:
        with ends_with_app():
            yield
    finally:
        if not isinstance(target, str):
            await access_of(target)
        else:
            cloud = managers.get_manager(target).cloud_provider
            await asyncio.gather(
                *(access_of(one.vault) for key, one in list(_known.items()) if key[0] == target),
                *([cloud_drivers.access_of(cloud)] if cloud_drivers.last_access(cloud) else []),
            )


async def read(vault: Any, keys: list[str]) -> dict[str, SecretStr]:
    """``keys`` from ``vault`` as its manager answers; a manager asked while sealed prompts (``active.read_open`` does
    not ask then). A refusal of this account is remembered, a read that worked ends it."""
    try:
        held = await managers.store_for(vault).load(keys)
    except StoreAccessDenied:
        with _telling(vault):
            _of(vault).denied.add(_place(vault))
        raise
    with _telling(vault):
        _of(vault).denied.discard(_place(vault))
    return held


async def sign_in(manager: str) -> tuple[bool, str]:
    """``manager``'s own sign-in, before it has a vault here: ``(worked, why not)``. One runs at a time, and it ends
    with the app."""
    async with using(manager):
        running = _opening.begin((manager, ""), lambda: managers.sign_in(manager), done=lambda _: None)
        return await _opening.join(running) or (False, "")


def refused(vault: Any) -> None:
    """A value was asked of ``vault`` while it is sealed: the session that asked, if one did, waits for it."""
    if session := calling_process():
        with _telling(vault):
            _of(vault).refused.add(session)


def session_ended(process_id: str) -> None:
    """The session is over, so it waits for no vault."""
    waited = [one for one in _known.values() if process_id in one.refused]
    for one in waited:
        one.refused.discard(process_id)
    if waited:
        announce_changed()


def _opened(vault: Any, answer: Optional[VaultAccessSpec]) -> None:
    """The open that ran ended with ``answer``, or was stopped (None). News either way: nobody is asked any more."""
    if answer is not None:
        known = _of(vault)
        known.denied.clear()
        _store(vault, answer)
        if answer.failure == OpenFailure.DENIED:  # signed in: only this vault is refused
            known.denied.add(_place(vault))
        elif answer.failure:
            known.failed = (answer.failure, answer.detail)
    announce_changed()


@contextmanager
def _telling(vault: Any) -> Iterator[None]:
    """Around a change to what is known of ``vault``: the app hears of it when :func:`last_access` shows it."""
    before = last_access(vault)
    yield
    if last_access(vault) != before:
        announce_changed()


def _keep(vault: Any, answer: VaultAccessSpec) -> VaultAccessSpec:
    with _telling(vault):
        _store(vault, answer)
    return last_access(vault)


def _of(vault: Any) -> _SignIn:
    return _known.setdefault(_sign_in(vault), _SignIn(vault))


def _store(vault: Any, answer: VaultAccessSpec) -> None:
    """Remember a manager's answer, and drop what it ends."""
    key, known = _sign_in(vault), _of(vault)
    known.vault, known.answer = vault, answer
    if answer.state == VaultAccess.OPEN:
        known.refused.clear()
    else:  # whoever signs in next may be somebody else
        known.denied.clear()
    if not answer.can_open:
        known.failed = _FINE
    if (waiting := _rechecks.pop(key, None)) is not None:
        waiting.cancel()
    if answer.state == VaultAccess.OPEN and (idle := managers.get_manager(key[0]).idle_seconds):
        # Detached: the caller's context may hold a request, or a database session that is over by then.
        _rechecks[key] = asyncio.get_running_loop().call_later(
            idle + _IDLE_MARGIN_S, lambda: create_detached_task(_ask_again(vault)), context=detached_context()
        )


async def _ask_again(vault: Any) -> None:
    try:
        await access_of(vault)
    except Exception as e:  # noqa: BLE001 — nobody waits for this answer
        logger.warning("[secrets] a vault's state could not be asked again: %s", type(e).__name__)


def _sign_in(vault: Any) -> tuple[str, str]:
    """``(manager, what tells its sign-ins apart)``: its ``status`` as it runs for ``vault`` (an account in it is
    another sign-in); the vault's own config when it has none."""
    manager, config = managers.vault_parts(vault)
    try:
        argv, env = managers.vault_command(vault, "status")
    except managers.UnknownSecretManager:
        argv, env = [], {}
    return manager, json.dumps([argv, env] if argv else config, sort_keys=True)


def cloud_of(vault: Any) -> str:
    """The cloud whose command line signs ``vault``'s manager in; "" when it signs in by itself."""
    try:
        cloud = managers.get_manager(managers.vault_parts(vault)[0]).cloud_provider
    except managers.UnknownSecretManager:
        return ""
    return cloud if cloud_drivers.known(cloud) else ""


def _place(vault: Any) -> str:
    """What tells the vaults of one sign-in apart."""
    return json.dumps(managers.vault_parts(vault)[1], sort_keys=True)


__all__ = [
    "CHANGED_TAG", "access_of", "announce_changed", "ask_cloud_again", "change_access", "cloud_changed", "cloud_of",
    "last_access", "read", "refused", "session_ended", "sign_in", "using",
]
