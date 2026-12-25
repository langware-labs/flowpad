"""The local person's own accounts, saved on their own profile: their Flowpad account, the accounts they connect here
(``MessageChannel.own_addresses``) and the ones they linked on the hub (``own_address_on_hub``). An account is saved
once: one the user takes off their profile comes back only when they connect it again (``again``).

An agent's accounts are nobody's, and a machine that only serves an agent has no local person to save them on.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

from flow_sdk.contacts.identity import email_key, key_of, keys_of, user_key
from flow_sdk.schema.data_spec.contact_profile_spec import ContactProfile

if TYPE_CHECKING:
    from flow_sdk.builtin.user import User

logger = logging.getLogger(__name__)


async def _me() -> "Optional[User]":
    from flow_sdk.builtin.trigger_arming import _deployed_agent_machine  # noqa: PLC0415
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    return None if _deployed_agent_machine() else await User.get_local()


async def _connected(me: "User", source: Any) -> list[ContactProfile]:
    """The accounts of ``me``, the local person, that ``source`` is connected to."""
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415
    from flow_sdk.ingest.driver_runtime import binding_of  # noqa: PLC0415
    from flow_sdk.sources.families import channel_class  # noqa: PLC0415
    from flow_sdk.stream_inbox.projection import is_agent_owner, owner_of  # noqa: PLC0415

    channel = channel_class(getattr(DataDriver.loaded(str(source.provider or "")), "cls", None))
    if channel is None or is_agent_owner(await owner_of(source, local_owner=me.typeid)):
        return []
    return [ContactProfile(channel=source.channel, address=a) for a in channel.own_addresses(binding_of(source))]


async def _linked_on_hub(user_id: str) -> list[ContactProfile]:
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.ingest.driver_runtime import DRIVERS  # noqa: PLC0415
    from flow_sdk.sources.families import channel_class  # noqa: PLC0415

    linked = await HubProxy.try_call("GET", "user", user_id, "profiles") or []
    channels = [channel for _, driver in DRIVERS.items() if (channel := channel_class(driver.cls)) is not None]
    return [
        ContactProfile(channel=channel.origin_kind, address=address)
        for account in linked for channel in channels
        if (address := channel.own_address_on_hub(str(account.get("provider") or ""), str(account.get("external_id") or "")))
    ]


async def _join(me: "User", accounts: list[ContactProfile], *, again: bool = False) -> None:
    """``accounts`` are the local person's: each goes on their card with when it was connected (``linked_at``, what
    ``User.trusts`` asks for). A contact that turns out to be them moves onto their own row."""
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    seen = {(channel, key_of(channel, address)) for channel, _, address in (k.partition(":") for k in me.linked_at)}
    fresh = [a for a in accounts if (a.channel, key_of(a.channel, a.address)) not in seen
             or (again and not me.lists(a.channel, a.address))]
    if not fresh:
        return
    now = datetime.now(timezone.utc)
    for account in fresh:
        me.list_account(account)
    listed = [p for a in fresh for p in me.lists(a.channel, a.address)]
    me.linked_at = {**me.linked_at, **{f"{p.channel}:{p.address}": now for p in listed}}
    me = await me.absorb(me.duplicates(await User.holding(keys_of(fresh))))
    await me.accounts_added(fresh)


async def _signed_in_as(me: "User", person: dict) -> "User":
    """``person`` (the hub's record) is who sits here. Somebody else than before: nothing of the last one stays."""
    from flow_sdk.builtin.user import User, normalize_email  # noqa: PLC0415

    user_id, email = str(person["id"]), normalize_email(person.get("email"))
    if me.user_id == user_id:
        return me
    if me.user_id:
        me.email, me.user_id, me.profiles, me.linked_at, me.trusted = None, None, [], {}, False
    me.take(User(user_id=user_id, email=email))
    rows = await User.holding({user_key(user_id), email_key(email)})
    # The hub gives an email to one account: whoever is filed here under it is the person who just signed in.
    same = {str(row.id): row for row in rows if email and row.email == email and not row.uname}
    return await me.absorb(list({**same, **{str(row.id): row for row in me.duplicates(rows)}}.values()))


async def learn_account(source: Any) -> None:
    """The user connected ``source``: its account is theirs. Never fails the connecting."""
    try:
        me = await _me()
        if me is not None:
            await _join(me, await _connected(me, source), again=True)
    except Exception:  # noqa: BLE001
        logger.warning("[contacts] the account of %s is not on the user's profile", source.id, exc_info=True)


async def learn_accounts() -> None:
    """Every account the user has connected or linked, and who is signed in: run at each catch-up, which it never
    fails."""
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
    from flow_sdk.cli.app_config import get_user  # noqa: PLC0415
    from flow_sdk.cli.auth.hub_login import hub_auth_available  # noqa: PLC0415

    async def connected(me: "User") -> list[ContactProfile]:
        return [a for source in await DataSource.get_all({}) or [] for a in await _connected(me, source)]

    async def linked(person: Optional[dict]) -> list[ContactProfile]:
        return await _linked_on_hub(str(person["id"])) if person is not None and hub_auth_available() else []

    try:
        me, person = await _me(), get_user()
        if me is None:
            return
        if person is not None:
            me = await _signed_in_as(me, person)
        here, there = await asyncio.gather(connected(me), linked(person))
        await _join(me, here + there)
    except Exception:  # noqa: BLE001
        logger.warning("[contacts] the user's own accounts are not up to date", exc_info=True)


__all__ = ["learn_account", "learn_accounts"]
