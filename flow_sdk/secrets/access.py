"""A vault's access on this machine — the one door to its state.

    access = await access_of(vault)                          # asks the manager; never prompts
    access = await change_access(vault, AccessChange.OPEN)   # its sign-in; the person may be asked
    await change_access(vault, AccessChange.CANCEL)          # stop asking them
    last_access(vault)                                       # the last answer, None before one; runs nothing

HOW a manager answers is its store's own (``SecretStore.access`` / ``open`` / ``close``). This module keeps the
last answer and says :data:`CHANGED_TAG` when one differs, so every surface shows the same state whoever changed
it. An answer is the SIGN-IN's, not the vault's: vaults whose ``status`` is the same command share it. It belongs
to this process: a manager can grant its sign-in per process session.

Beside the state it keeps what a person needs to see of a sign-in (``VaultAccessSpec``): an open that runs, why the
last one failed, how many sessions were refused a value while it was sealed. One fact is the vault's alone: that
this account may not read it (:func:`reading`).

A manager that seals itself (``idle_seconds``) tells nobody. Its sign-in is asked again ONCE that time has passed
since it was last used — never on a poll: asking may count as a use, and would hold it open.
"""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager, contextmanager
from typing import Any, AsyncIterator, Iterator, Optional

from flow_sdk.core.pending_change import PendingChanges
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

#: ``{sign-in: (a vault to ask it through, its last answer)}`` (:func:`_sign_in`).
_known: dict[tuple[str, str], tuple[Any, VaultAccessSpec]] = {}
_rechecks: dict[tuple[str, str], asyncio.TimerHandle] = {}
#: The open that runs for a sign-in: the person is being asked.
_opening = PendingChanges()
#: ``{sign-in: the sessions refused a value since it was last open}``.
_refused: dict[tuple[str, str], set[str]] = {}
#: ``{sign-in: its vaults this account may not read}`` (:func:`_place`).
_denied: dict[tuple[str, str], set[str]] = {}


def announce_changed() -> None:
    """Tell the app to read the vaults again. Names nothing but the subject."""
    from flow_sdk.tags import emit_tag, target_of  # noqa: PLC0415

    emit_tag(CHANGED_TAG, target_of("secret_manager", "vaults"), {})


def last_access(vault: Any) -> Optional[VaultAccessSpec]:
    """The last answer for ``vault`` with what is known beside it; None when it was never asked here. Runs nothing."""
    key = _sign_in(vault)
    answer, waiting = _known.get(key, (None, None))[1], _opening.running(key)
    if answer is None and not waiting:
        return None
    return (answer or VaultAccessSpec(state=VaultAccess.UNKNOWN)).model_copy(
        update={"waiting": waiting, "denied": _place(vault) in _denied.get(key, ()), "sessions": len(_refused.get(key, ()))}
    )


async def access_of(vault: Any) -> VaultAccessSpec:
    """Is ``vault`` open on this machine? Asks its manager, which never prompts for this."""
    try:
        store = managers.store_for(vault)
    except managers.UnknownSecretManager:
        return _keep(vault, VaultAccessSpec(state=VaultAccess.NOT_INSTALLED))
    return _keep(vault, await store.access())


async def change_access(vault: Any, change: AccessChange) -> VaultAccessSpec:
    """Open ``vault`` (its manager may ask the person, in its own app or browser), seal it, or stop an open that
    runs, and answer the state after. One open runs per sign-in: asking again joins it, and it goes on when whoever
    asked is gone."""
    store, key = managers.store_for(vault), _sign_in(vault)
    if change == AccessChange.OPEN:
        with _telling(vault):
            opening = _opening.begin(key, store.open, done=lambda answer: _opened(vault, answer))
            if key in _known:  # a new try: why the last one failed is over
                _known[key] = (vault, _known[key][1].model_copy(update={"failure": OpenFailure.NONE, "detail": ""}))
        await _opening.join(opening)
        return last_access(vault) or await access_of(vault)
    await _opening.cancel(key)
    return _keep(vault, await store.close()) if change == AccessChange.CLOSE else await access_of(vault)


@asynccontextmanager
async def using(target: Any) -> AsyncIterator[None]:
    """Around a command that can sign in, or find nobody signed in: the state is asked again after, however it
    ended. ``target`` is the vault it works on, or a manager's name for every sign-in of it known here."""
    try:
        yield
    finally:
        vaults = [vault for key, (vault, _) in _known.items() if key[0] == target] if isinstance(target, str) else [target]
        await asyncio.gather(*(access_of(vault) for vault in vaults))


@contextmanager
def reading(vault: Any) -> Iterator[None]:
    """Around a read of ``vault``'s values: a refusal of this account is remembered, a read that worked ends it."""
    try:
        yield
    except StoreAccessDenied:
        with _telling(vault):
            _denied.setdefault(_sign_in(vault), set()).add(_place(vault))
        raise
    with _telling(vault):
        _denied.get(_sign_in(vault), set()).discard(_place(vault))


def refused(vault: Any) -> None:
    """A value was asked of ``vault`` while it is sealed: the session that asked, if one did, waits for it."""
    if session := calling_process():
        with _telling(vault):
            _refused.setdefault(_sign_in(vault), set()).add(session)


def session_ended(process_id: str) -> None:
    """The session is over, so it waits for no vault."""
    waited = [sessions for sessions in _refused.values() if process_id in sessions]
    for sessions in waited:
        sessions.discard(process_id)
    if waited:
        announce_changed()


def _opened(vault: Any, answer: Optional[VaultAccessSpec]) -> None:
    """The open that ran ended with ``answer``, or was stopped (None). News either way: nobody is asked any more."""
    if answer is not None:
        denied = answer.failure == OpenFailure.DENIED  # signed in: only this vault is refused
        _denied.pop(_sign_in(vault), None)
        _store(vault, answer.model_copy(update={"failure": OpenFailure.NONE}) if denied else answer)
        if denied:
            _denied[_sign_in(vault)] = {_place(vault)}
    announce_changed()


@contextmanager
def _telling(vault: Any) -> Iterator[None]:
    """Around a change to what is known of ``vault``: the app hears of it when :func:`last_access` shows it."""
    before = last_access(vault)
    yield
    if last_access(vault) != before:
        announce_changed()


def _keep(vault: Any, access: VaultAccessSpec) -> VaultAccessSpec:
    with _telling(vault):
        _store(vault, access)
    return last_access(vault)


def _store(vault: Any, access: VaultAccessSpec) -> None:
    """Remember a manager's answer, and drop what it ends."""
    key = _sign_in(vault)
    before = _known.get(key, (None, None))[1]
    if access.state == VaultAccess.OPEN:
        _refused.pop(key, None)
    else:  # whoever signs in next may be somebody else
        _denied.pop(key, None)
        if before is not None and before.failure and not access.failure and access.can_open:
            access = access.model_copy(update={"failure": before.failure, "detail": before.detail})
    _known[key] = (vault, access)
    if (waiting := _rechecks.pop(key, None)) is not None:
        waiting.cancel()
    if access.state == VaultAccess.OPEN and (idle := managers.get_manager(key[0]).idle_seconds):
        # Detached: the caller's context may hold a request, or a database session that is over by then.
        _rechecks[key] = asyncio.get_running_loop().call_later(
            idle + _IDLE_MARGIN_S, lambda: create_detached_task(_ask_when_idle(vault)), context=detached_context()
        )


async def _ask_when_idle(vault: Any) -> None:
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


def _place(vault: Any) -> str:
    """What tells the vaults of one sign-in apart."""
    return json.dumps(managers.vault_parts(vault)[1], sort_keys=True)


__all__ = [
    "CHANGED_TAG", "access_of", "announce_changed", "change_access", "last_access", "reading", "refused",
    "session_ended", "using",
]
