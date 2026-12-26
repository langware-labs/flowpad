"""The verbs: what a conversation needs, asking for it, giving it, installing it, removing it."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any, Iterable, Optional, Union

from flow_sdk.asset_exchange import hub, status
from flow_sdk.asset_exchange.possession import (
    copies_of,
    describe,
    entity_of,
    find_here,
    keeps_its_id,
    needs_of,
    on_disk,
    what_to_give,
)
from flow_sdk.asset_exchange.reading import Exchange, Facts, Shared, arrived, line_of, read
from flow_sdk.icons.registry import FAMILY as ICON_PACK
from flow_sdk.schema.data_spec.asset_exchange_spec import (
    ASSET_NEED_TYPE,
    ASSET_REQUEST_TYPE,
    ASSET_SHARE_TYPE,
    AssetExchangeLine,
    AssetNeed,
    AssetRequest,
    AssetShare,
    ExchangedAsset,
)
from flow_sdk.schema.data_spec.project_manifest_spec import split_typeid

if TYPE_CHECKING:
    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.builtin.flow_message import FlowMessage
    from flow_sdk.builtin.message_attachment import MessageAttachment
    from flow_sdk.core import Entity
    from flow_sdk.fs_store.type_id import TypeId

logger = logging.getLogger(__name__)

#: Why an install failed when the files did not come through. They may yet: it is tried again when they do.
_STOPPED = "the download stopped"

#: An asset as the verbs take it: the row, its typeid, or — for one that is not here — the typeid a message named.
AnyAsset = Union["Entity", "TypeId", str]


class ExchangeRefused(ValueError):
    """What was asked cannot be done; the message is for the person."""


class WaitsForAClick(Exception):
    """Flowpad itself would run something in it, so nothing installs it but the person's own Install."""


class AssetExchange:
    """``conversation.assets``: the assets of one Flowpad conversation."""

    def __init__(self, conversation: "Conversation") -> None:
        self._conversation = conversation
        self._id = str(conversation.id)

    # ── reading ──────────────────────────────────────────────────────────────

    async def list(self, *, wait: bool = True) -> list[AssetExchangeLine]:
        """One line per asset the conversation names. ``wait=False`` does not wait for the hub: an asset it was not
        asked about yet is ``checking``, and ``asset_exchange.changed`` is said when it answers."""
        from flow_sdk.request_context.detached import create_detached_task  # noqa: PLC0415

        people = [m for m in self._conversation.members or [] if isinstance(m, dict)]
        me = await _me()
        others = [str(m.get("name") or m.get("email") or "") for m in people if str(m.get("user_id") or "") not in me]
        lines, unasked = [], []
        for x in await self._exchanges(me):
            facts = await self._facts(x, wait=wait)
            answer = hub.last_answer(x.asset.typeid)
            if not facts.local and (answer is None or answer.stale):
                unasked.append(x.asset.typeid)
            lines.append(line_of(x, facts, others))
        if unasked:
            create_detached_task(self._ask_hub(unasked), name=f"asset-exchange-hub:{self._id}")
        return lines

    async def needed(self, type_name: str) -> list[ExchangedAsset]:
        """The assets of one type this conversation says it needs, in the order they were named."""
        return [x.asset for x in await self._exchanges() if x.needed and x.asset.type == type_name]

    async def _exchanges(self, me: Optional[set[str]] = None) -> list[Exchange]:
        messages = await self._conversation.messages()
        found = read(messages, me if me is not None else await _me())
        return [*found, *await self._missing_icons(messages, {x.asset.typeid for x in found})]

    async def _missing_icons(self, messages: "list[FlowMessage]", named: set[str]) -> list[Exchange]:
        """The icon packs that what was installed from here is drawn with, and that did not come along: it shows its
        type's icon meanwhile, so the conversation needs them without anybody having to say so."""
        from flow_sdk.app.actions.message_attachment_action import installed_entity  # noqa: PLC0415
        from flow_sdk.builtin.message_attachment import MessageAttachment  # noqa: PLC0415
        from flow_sdk.icons.registry import PERSONAL_PACK, personal_pack_title  # noqa: PLC0415

        senders = {str(message.id): str(message.sender_name or "") for message in messages}
        missing: dict[str, Exchange] = {}
        for row in await MessageAttachment.get_all({"conversation_id": self._id}) or []:
            entity = await installed_entity(row) if row.installed and row.flow_message_id in senders else None
            pack = getattr(entity, "icon_pack", None)
            if not pack or pack in named or pack in missing or on_disk(await entity_of(pack)):
                continue
            kind = str(getattr(entity, entity.type_info.icon_field) or "").rpartition(".")[0]
            owner = senders[row.flow_message_id] if kind.startswith(PERSONAL_PACK) else ""
            missing[pack] = Exchange(
                asset=ExchangedAsset(typeid=pack, name=kind, title=personal_pack_title(owner)),
                message_id=row.flow_message_id,
                needed=True,
            )
        return list(missing.values())

    async def _facts(self, x: Exchange, *, wait: bool) -> Facts:
        typeid = x.asset.typeid
        here = await find_here(x.asset)
        if here is not None:
            row = next(iter(await self._installed(x)), None)
            return Facts(
                local=str(here.typeid),
                removable=row is not None,
                on_hub=row is not None and hub.came_from_hub(row),
                published_by=row.published_by if row is not None else "",
                installing=status.installing(self._id, typeid),
            )
        if wait:
            await hub.ask(typeid)
        answer = hub.last_answer(typeid)
        copy = answer.copy if answer else None
        return Facts(
            asking_hub=answer is None,
            on_hub=copy is not None,
            published_by=copy.published_by if copy else "",
            installing=status.installing(self._id, typeid),
            failure=status.failure(self._id, typeid),
        )

    async def _ask_hub(self, typeids: Iterable[str]) -> None:
        async def _news(typeid: str) -> bool:
            before = hub.last_answer(typeid)
            copy = await hub.ask(typeid)
            return before is None or before.copy != copy

        if any(await asyncio.gather(*(_news(typeid) for typeid in typeids))):
            status.changed(self._id)

    async def _installed(self, x: Exchange) -> "list[MessageAttachment]":
        return [row for row in await copies_of(x.asset) if row.installed and row.conversation_id == self._id]

    async def _named(self, asset: AnyAsset) -> Optional[Exchange]:
        typeid = str(getattr(asset, "typeid", asset))
        found = await self._exchanges()
        exact = next((x for x in found if x.asset.typeid == typeid), None)
        if exact is not None:
            return exact
        for x in found:  # named by the id it has on this machine
            here = await find_here(x.asset)
            if here is not None and str(here.typeid) == typeid:
                return x
        return None

    async def _asset(self, asset: AnyAsset) -> ExchangedAsset:
        """The asset as this conversation already names it, else as this machine has it."""
        x = await self._named(asset)
        if x is not None:
            return x.asset
        entity = asset if hasattr(asset, "get_type") else await entity_of(str(asset))
        if entity is None:
            raise ExchangeRefused(f"{asset} is not on this machine, and nobody named it in this conversation")
        try:
            return await describe(await what_to_give(entity))
        except ValueError as exc:
            raise ExchangeRefused(str(exc)) from exc

    # ── saying ───────────────────────────────────────────────────────────────

    # ``text``: the person's own words, shown as their message. Without it the asset's line says it all, and the
    # message shows only on a Flowpad too old to draw the line.

    async def need(self, asset: AnyAsset, *, text: str = "") -> "FlowMessage":
        """Say this conversation needs the asset: everyone sees whether they have it, and who can give it to them."""
        return await self._send_need(await self._asset(asset), text)

    async def _send_need(self, wanted: ExchangedAsset, text: str = "") -> "FlowMessage":
        value = AssetNeed(asset=wanted, said=bool(text))
        return await self._send(text or f"This conversation needs “{wanted.label}”.", ASSET_NEED_TYPE, value)

    async def request(self, asset: AnyAsset, *, text: str = "") -> "FlowMessage":
        """Ask everyone in the conversation for the asset. It installs by itself once somebody shares it."""
        wanted = await self._asset(asset)
        value = AssetRequest(asset=wanted, said=bool(text))
        return await self._send(text or f"I need “{wanted.label}”.", ASSET_REQUEST_TYPE, value)

    async def share(self, asset: AnyAsset, *, text: str = "", include_gitignored: bool = False) -> "FlowMessage":
        """Give the asset to everyone in the conversation, with what it needs to work. What it needs and is not here
        either, the conversation then needs."""
        wanted = await self._asset(asset)
        here = await find_here(wanted)
        if here is None:
            raise ExchangeRefused(f"“{wanted.label}” is not on this machine")
        along, missing = await needs_of(here)
        value = AssetShare(
            asset=wanted, said=bool(text), sent=str(here.typeid), needs=[await describe(e) for e in along]
        )
        sent = await self._send(
            text or f"Here is “{wanted.label}”.",
            ASSET_SHARE_TYPE,
            value,
            files=[here, *along],
            include_gitignored=include_gitignored,
        )
        for typeid in missing:
            if split_typeid(typeid)[0] == ICON_PACK:
                continue  # whoever installs it is told by ``_missing_icons``
            copy = await hub.ask(typeid)
            name = copy.entry.name if copy else ""
            await self._send_need(ExchangedAsset(typeid=typeid, name=name or split_typeid(typeid)[0]))
        return sent

    async def _send(self, text: str, kind: str, value: Any, *, files: Iterable[Any] = (), include_gitignored: bool = False):
        from flow_sdk.builtin.flow_message import value_attachment  # noqa: PLC0415
        from flow_sdk.schema.data_spec.channel_spec import ChannelTransport  # noqa: PLC0415

        if self._conversation.channel_spec.transport != ChannelTransport.FLOWPAD:
            raise ExchangeRefused("assets are given in a Flowpad conversation, not on another channel")
        request = {
            "text": text,
            "attachment": [value_attachment(kind, value.asset.id, value.model_dump(mode="json", exclude_defaults=True))],
            "asset_references": [str(f.typeid) for f in files],
            "share_config": {"transfer_mode": "copy", "include_gitignored": include_gitignored},
        }
        return await self._conversation.send_request(request)

    # ── having ───────────────────────────────────────────────────────────────

    async def install(self, asset: AnyAsset) -> str:
        """Put the asset on this machine — from the hub when it is published there, else from the message that shared
        it — in the conversation's project, or for this person only when it has none. Nothing in it is started.
        Answers its typeid here."""
        x = await self._named(asset)
        if x is None:
            raise ExchangeRefused(f"nobody named {asset} in this conversation")
        here = await find_here(x.asset)
        if here is not None:
            return str(here.typeid)
        with status.install_shown(self._id, x.asset.typeid) as mine:
            if not mine:
                raise ExchangeRefused(f"“{x.asset.label}” is already installing")
            return await self._bring(x)

    async def _bring(self, x: Exchange, *, unattended: bool = False) -> str:
        """``unattended``: nobody clicked, so nothing comes in that Flowpad itself would run (``WaitsForAClick``)."""
        copy = await hub.ask(x.asset.typeid)
        if copy is not None:
            try:
                await self._install_published(x, x.asset, copy, unattended)
            except WaitsForAClick:
                raise
            except Exception as exc:
                if x.share is None:
                    raise
                logger.info("[asset-exchange] %s from the hub failed, using the shared copy: %s", x.asset.typeid, exc)
                await self._install_shared(x, unattended)
        elif x.share is not None:
            await self._install_shared(x, unattended)
        else:
            raise ExchangeRefused(f"“{x.asset.label}” was not found")
        here = await find_here(x.asset)
        if here is None:
            raise ExchangeRefused("its files arrived, but it could not be read")
        return str(here.typeid)

    async def _install_published(self, x: Exchange, asset: ExchangedAsset, copy: hub.HubCopy, unattended: bool) -> None:
        row = await hub.stage(asset, copy, message_id=x.message_id, conversation_id=self._id)
        if unattended:
            await _check_nothing_runs([row])
        await self._install(row, asset)
        for typeid in (await needs_of(await find_here(asset)))[1]:
            also = await hub.ask(typeid)
            if also is not None:
                await self._install_published(x, ExchangedAsset(typeid=typeid, name=also.entry.name or typeid), also, unattended)

    async def _install_shared(self, x: Exchange, unattended: bool) -> None:
        share = x.share
        rows = await self._received(share)
        if unattended:
            await _check_nothing_runs(rows.values())
        for asset, sent in [*((n, n.typeid) for n in share.needs), (x.asset, share.sent)]:
            row = rows.get(sent)
            if row is None:
                raise ExchangeRefused(f"“{asset.label}” did not arrive with the message")
            if asset is x.asset or await find_here(asset) is None:
                await self._install(row, asset)

    async def _received(self, share: Shared) -> "dict[str, MessageAttachment]":
        """The files of one share, downloaded when they are not here yet: ``{sender's typeid: attachment}``."""
        from flow_sdk.app.actions.flow_message_action import _bring_bundle  # noqa: PLC0415
        from flow_sdk.builtin.flow_message import BODY_FILENAME, FlowMessage  # noqa: PLC0415
        from flow_sdk.builtin.message_attachment import MessageAttachment  # noqa: PLC0415

        message = await FlowMessage.get_one({"id": share.message_id})
        if message is None or not await _bring_bundle(
            share.message_id, message.attachment_filename or BODY_FILENAME, body_status=message.body_status
        ):
            raise ExchangeRefused(_STOPPED)
        rows = await MessageAttachment.get_all({"flow_message_id": share.message_id}) or []
        return {str(row.target_typeid): row for row in rows}

    async def _install(self, row: "MessageAttachment", asset: ExchangedAsset) -> None:
        from flow_sdk.app.actions.message_attachment_action import (  # noqa: PLC0415
            _project_mount,
            handle_attachment_install,
        )
        from flow_sdk.server.routes.bootstrap import get_or_create_local_user  # noqa: PLC0415

        if not keeps_its_id(asset.type) and row.name != asset.name:
            raise ExchangeRefused(f"what was shared is “{row.name}”, not “{asset.label}”")
        mount = await _project_mount(self._conversation.project_id)
        in_project = mount is not None and mount.is_dir()
        if row.asset_id != asset.id:
            row.stands_for = asset.typeid
            await row.save(notify=False)
        answer = await handle_attachment_install(
            str(row.id),
            "project" if in_project else "user",
            self._conversation.project_id if in_project else None,
            someone_typeid=(await get_or_create_local_user()).typeid,
            start=False,
        )
        if getattr(answer, "status", "") != "SUCCESS":
            data = getattr(answer, "data", None)
            if isinstance(data, dict) and data.get("asset_conflict"):
                raise ExchangeRefused(f"you already have another “{asset.label}”")
            raise ExchangeRefused(str(getattr(answer, "message", "") or "it could not be installed"))

    async def remove(self, asset: AnyAsset) -> None:
        """Take back what Install put on this machine, with what came along for it. A copy that was here before stays,
        and so does what another asset still needs."""
        from flow_sdk.app.actions.message_attachment_action import handle_attachment_uninstall  # noqa: PLC0415
        from flow_sdk.builtin.message_attachment import MessageAttachment  # noqa: PLC0415

        x = await self._named(asset)
        rows = await self._installed(x) if x is not None else []
        if not rows:
            raise ExchangeRefused("it was not installed from this conversation")
        own = {str(row.id) for row in rows}
        along = [
            row
            for message_id in {row.flow_message_id for row in rows}
            for row in await MessageAttachment.get_all({"flow_message_id": message_id}) or []
            if row.installed and str(row.id) not in own
        ]
        still_needed = await self._needed_beside(x, {*own, *(str(row.id) for row in along)}) if along else set()
        for row in [*rows, *(row for row in along if row.local_typeid not in still_needed)]:
            await handle_attachment_uninstall(str(row.id))

    async def _needed_beside(self, x: Exchange, going: set[str]) -> set[str]:
        """What stays here for a reason of its own: named in this conversation, or needed by something else that was
        installed, from any conversation."""
        from flow_sdk.app.actions.message_attachment_action import installed_entity  # noqa: PLC0415
        from flow_sdk.builtin.message_attachment import AttachmentScope, MessageAttachment  # noqa: PLC0415

        named = [await find_here(other.asset) for other in await self._exchanges() if other.asset.typeid != x.asset.typeid]
        needed = {str(entity.typeid) for entity in named if entity is not None}
        installed = [
            await installed_entity(row)
            for scope in AttachmentScope
            for row in await MessageAttachment.get_all({"scope": scope.value}) or []
            if str(row.id) not in going
        ]
        for entity in [*named, *installed]:
            if entity is not None and entity.asset_ref:
                needed |= {str(e.typeid) for e in (await needs_of(entity))[0]}
        return needed


async def _me() -> set[str]:
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    return await User.self_ids()


async def _check_nothing_runs(rows: "Iterable[MessageAttachment]") -> None:
    for row in rows:
        if "flowpad" in await row.runs_when_installed():
            raise WaitsForAClick(f"Flowpad would run “{row.name}”")


async def share_arrived(message_id: str) -> bool:
    """A message is here, or its sender was approved: when it gives something this person asked for in that conversation,
    bring its files and install it. Not when they once removed it, not from somebody they have not approved, and not when
    Flowpad itself would run something in it — those wait for their click. Never raises: a failed install is on the line,
    with Retry. False when the message or its files are not here yet: say it again once they are."""
    try:
        return await _install_if_asked_for(message_id)
    except Exception as exc:  # noqa: BLE001 — the message itself arrived
        logger.info("[asset-exchange] what message %s gives was not installed: %s", message_id, exc)
        return False


async def _install_if_asked_for(message_id: str) -> bool:
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

    message = await FlowMessage.get_one({"id": message_id})
    if message is None:
        return False
    if not message.conversation_id or not message.asset_typeids():
        return True
    me = await _me()
    if not arrived(message, str(message.sender_id or "") in me):
        return False
    conversation = await Conversation.get_one({"id": str(message.conversation_id)})
    if conversation is None:
        return False
    exchange, conversation_id = conversation.assets, str(conversation.id)
    found = next(((x, s) for x in await exchange._exchanges(me) for s in x.shares if s.message_id == message_id), None)
    if found is None:
        return True
    given, share = found
    typeid = given.asset.typeid
    status.changed(conversation_id)  # it can be installed now
    if (
        "me" not in given.requests
        or share.held
        or status.failure(conversation_id, typeid) not in ("", _STOPPED)
        or any(row.installed_at for row in await copies_of(given.asset) if row.conversation_id == conversation_id)
        or await find_here(given.asset) is not None
    ):
        return True
    with status.install_shown(conversation_id, typeid) as mine:
        if mine:
            try:
                await exchange._bring(given, unattended=True)
            except WaitsForAClick as waits:
                logger.info("[asset-exchange] %s waits for its Install: %s", typeid, waits)
    return True
