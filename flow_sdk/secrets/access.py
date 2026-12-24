"""A vault's access on this machine — the one door to its state.

    access = await access_of(vault)                          # asks the manager; never prompts
    access = await change_access(vault, AccessChange.OPEN)   # its sign-in; the person may be asked
    last_access(vault)                                       # the last answer, None before one; runs nothing

HOW a manager answers is its store's own (``SecretStore.access`` / ``open`` / ``close``). This module keeps the
last answer and says :data:`CHANGED_TAG` when one differs, so every surface shows the same state whoever changed
it. An answer is the SIGN-IN's, not the vault's: vaults whose ``status`` is the same command share it. It belongs
to this process: a manager can grant its sign-in per process session.

A manager that seals itself (``idle_seconds``) tells nobody. Its sign-in is asked again ONCE that time has passed
since it was last used — never on a poll: asking may count as a use, and would hold it open.
"""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Optional

from flow_sdk.request_context.detached import create_detached_task, detached_context
from flow_sdk.schema.data_spec.secret_vault_spec import AccessChange, VaultAccess, VaultAccessSpec
from flow_sdk.secrets import managers

logger = logging.getLogger(__name__)

#: A vault's access, or which vaults there are and which is in use, changed here: read them again.
CHANGED_TAG = "secrets.changed"
#: Past the manager's own idle time, so the one question finds the vault already sealed.
_IDLE_MARGIN_S = 15.0

#: ``{sign-in: (a vault to ask it through, its last answer)}`` (:func:`_sign_in`).
_known: dict[tuple[str, str], tuple[Any, VaultAccessSpec]] = {}
_rechecks: dict[tuple[str, str], asyncio.TimerHandle] = {}


def announce_changed() -> None:
    """Tell the app to read the vaults again. Names nothing but the subject."""
    from flow_sdk.tags import emit_tag, target_of  # noqa: PLC0415

    emit_tag(CHANGED_TAG, target_of("secret_manager", "vaults"), {})


def last_access(vault: Any) -> Optional[VaultAccessSpec]:
    """The last answer for ``vault``; None when it was never asked here. Runs nothing."""
    return _known.get(_sign_in(vault), (None, None))[1]


async def access_of(vault: Any) -> VaultAccessSpec:
    """Is ``vault`` open on this machine? Asks its manager, which never prompts for this."""
    try:
        store = managers.store_for(vault)
    except managers.UnknownSecretManager:
        return _keep(vault, VaultAccessSpec(state=VaultAccess.NOT_INSTALLED))
    return _keep(vault, await store.access())


async def change_access(vault: Any, change: AccessChange) -> VaultAccessSpec:
    """Open ``vault`` (its manager may ask the person, in its own app or browser) or seal it, and answer the
    state after."""
    store = managers.store_for(vault)
    return _keep(vault, await (store.open() if change == AccessChange.OPEN else store.close()))


@asynccontextmanager
async def using(target: Any) -> AsyncIterator[None]:
    """Around a command that can sign in, or find nobody signed in: the state is asked again after, however it
    ended. ``target`` is the vault it works on, or a manager's name for every sign-in of it known here."""
    try:
        yield
    finally:
        vaults = [vault for key, (vault, _) in _known.items() if key[0] == target] if isinstance(target, str) else [target]
        await asyncio.gather(*(access_of(vault) for vault in vaults))


def _keep(vault: Any, access: VaultAccessSpec) -> VaultAccessSpec:
    key, before = _sign_in(vault), last_access(vault)
    _known[key] = (vault, access)
    if (waiting := _rechecks.pop(key, None)) is not None:
        waiting.cancel()
    if access.state == VaultAccess.OPEN and (idle := managers.get_manager(key[0]).idle_seconds):
        # Detached: the caller's context may hold a request, or a database session that is over by then.
        _rechecks[key] = asyncio.get_running_loop().call_later(
            idle + _IDLE_MARGIN_S, lambda: create_detached_task(_ask_when_idle(vault)), context=detached_context()
        )
    if access != before:
        announce_changed()
    return access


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


__all__ = ["CHANGED_TAG", "access_of", "announce_changed", "change_access", "last_access", "using"]
