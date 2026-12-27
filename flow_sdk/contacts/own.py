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


def _channels() -> dict[str, Any]:
    """Every loaded driver that is a message channel: its name, its channel class."""
    from flow_sdk.ingest.driver_runtime import DRIVERS  # noqa: PLC0415
    from flow_sdk.sources.families import channel_class  # noqa: PLC0415

    return {name: channel for name, driver in DRIVERS.items() if (channel := channel_class(driver.cls)) is not None}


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

    linked, channels = await HubProxy.try_call("GET", "user", user_id, "profiles") or [], _channels().values()
    return [
        ContactProfile(channel=channel.origin_kind, address=address)
        for account in linked for channel in channels
        if (address := channel.own_address_on_hub(str(account.get("provider") or ""), str(account.get("external_id") or "")))
    ]


async def _join(accounts: list[ContactProfile], *, again: bool = False) -> None:
    """``accounts`` are the local person's: each goes on their card with when it was connected (``linked_at``, what
    ``User.trusts`` asks for). A contact that turns out to be them moves onto their own row."""
    from flow_sdk.builtin.user import User  # noqa: PLC0415
    from flow_sdk.db import get_db_driver  # noqa: PLC0415

    async with get_db_driver().write_transaction():  # read and write in one step: nothing written meanwhile is lost
        me = await User.get_local()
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


async def _signed_in_as(person: dict) -> "User":
    """``person`` (the hub's record) is who sits here, by the name their account has unless they typed one of their own
    (``name_overridden``). Somebody else than before: nothing of the last one stays."""
    from flow_sdk.builtin.agent_calls import retitle_calls  # noqa: PLC0415
    from flow_sdk.builtin.user import User, normalize_email  # noqa: PLC0415
    from flow_sdk.db import get_db_driver  # noqa: PLC0415

    user_id, email, name = str(person["id"]), normalize_email(person.get("email")), (person.get("name") or "").strip()
    async with get_db_driver().write_transaction():  # read and write in one step (``User.upsert_contact``)
        me = await User.get_local()
        if me.user_id and me.user_id != user_id:
            me.email, me.user_id, me.profiles, me.linked_at, me.trusted = None, None, [], {}, False
            me.name_overridden = False
        renamed = bool(name) and name != me.name and not me.name_overridden
        if me.user_id == user_id and not renamed:
            return me
        if renamed:
            me.name = name
        me.take(User(user_id=user_id, email=email))
        # The hub gives an email to one account: whoever is filed here under it is the person who just signed in.
        me = await me.absorb([
            row for row in await User.holding({user_key(user_id), email_key(email)})
            if not row.uname and (me.is_same_person(row) or (email and row.email == email))
        ])
    if renamed:
        await retitle_calls(set(me.person_keys))
    return me


async def learn_account(source: Any) -> None:
    """The user connected ``source``: its account is theirs. Never fails the connecting."""
    try:
        me = await _me()
        if me is not None:
            await _join(await _connected(me, source), again=True)
    except Exception:  # noqa: BLE001
        logger.warning("[contacts] the account of %s is not on the user's profile", source.id, exc_info=True)


async def learn_accounts() -> None:
    """Every account the user has connected or linked, and who is signed in: run at each catch-up, which it never
    fails."""
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
    from flow_sdk.cli.app_config import get_user  # noqa: PLC0415
    from flow_sdk.cli.auth.hub_login import hub_auth_available  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

    async def connected(me: "User") -> list[ContactProfile]:
        channels = QueryFilter(match=ExpressionNode(op=QueryOp.IN, operands=["provider", list(_channels())]))
        return [a for source in await DataSource.get_all(channels) or [] for a in await _connected(me, source)]

    async def linked(person: Optional[dict]) -> list[ContactProfile]:
        return await _linked_on_hub(str(person["id"])) if person is not None and hub_auth_available() else []

    try:
        me, person = await _me(), get_user()
        if me is None:
            return
        if person is not None:
            me = await _signed_in_as(person)
        here, there = await asyncio.gather(connected(me), linked(person))
        await _join(here + there)
    except Exception:  # noqa: BLE001
        logger.warning("[contacts] the user's own accounts are not up to date", exc_info=True)


__all__ = ["learn_account", "learn_accounts"]
