"""What the messages of a conversation say about each asset, and the line that follows from it. Pure: no database, no
network; what is on this machine comes in as :class:`Facts`."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from flow_sdk.schema.data_spec.asset_exchange_spec import (
    ASSET_NEED_TYPE,
    ASSET_REQUEST_TYPE,
    ASSET_SHARE_TYPE,
    AssetExchangeLine,
    AssetNeed,
    AssetRequest,
    AssetShare,
    ExchangedAsset,
    ExchangePerson,
)

_VALUES = {ASSET_NEED_TYPE: AssetNeed, ASSET_REQUEST_TYPE: AssetRequest, ASSET_SHARE_TYPE: AssetShare}


@dataclass(frozen=True)
class Shared:
    """One message that gave the asset."""

    message_id: str
    by: ExchangePerson
    sent: str
    needs: tuple[ExchangedAsset, ...] = ()
    #: By somebody this person has not approved (``stream_inbox.trust``): it can be installed, never by itself.
    held: bool = False


@dataclass
class Exchange:
    """Everything the conversation says about one asset."""

    asset: ExchangedAsset
    message_id: str
    needed: bool = False
    #: Who asked, by id; this machine's person as ``me``, whichever of their ids they asked with.
    requests: dict[str, ExchangePerson] = field(default_factory=dict)
    #: Oldest first. One answers everyone who asked, before it or after: two machines' clocks never decide who waits.
    shares: list[Shared] = field(default_factory=list)

    @property
    def share(self) -> Optional[Shared]:
        """The newest one by somebody approved, else the newest: a stranger's copy never takes the place of a known one."""
        return next((s for s in reversed(self.shares) if not s.held), self.shares[-1] if self.shares else None)

    def waiting(self, *, here: bool) -> list[ExchangePerson]:
        """Who asked and nobody answered. Not this person when they have it ``here`` after all."""
        return [] if self.shares else [p for p in self.requests.values() if not (here and p.me)]


@dataclass(frozen=True)
class Facts:
    """This machine's side of one asset."""

    #: Its typeid here; "" when it is not.
    local: str = ""
    removable: bool = False
    #: The hub has not answered yet.
    asking_hub: bool = False
    #: Its published copy can be installed, or is what was installed.
    on_hub: bool = False
    published_by: str = ""
    installing: bool = False
    failure: str = ""


def _value(message: Any, kind: str) -> Any:
    """The value of ``kind`` a message carries under its own asset's id, or None — a broken one is no value."""
    from flow_sdk.asset_exchange.possession import exchangeable  # noqa: PLC0415
    from flow_sdk.builtin.flow_message import carried_value  # noqa: PLC0415

    carried = carried_value(message.attachment, kind)
    if carried is None:
        return None
    try:
        value = _VALUES[kind].model_validate(carried[1])
    except ValueError:
        return None
    return value if carried[0] == value.asset.id and exchangeable(value.asset.type) else None


def _gives_what_it_says(value: AssetShare, attached: Iterable[str]) -> bool:
    """The asset it names is really attached. An asset that keeps its id everywhere arrives under that id; only one
    whose id comes from where it lies may arrive under another."""
    from flow_sdk.asset_exchange.possession import keeps_its_id  # noqa: PLC0415

    if value.sent not in attached or value.sent.split("-", 1)[0] != value.asset.type:
        return False
    return value.sent == value.asset.typeid or not keeps_its_id(value.asset.type)


def _arrived(message: Any, mine: bool) -> bool:
    """Its files can be had: they are on the hub, or they came from here."""
    status = getattr(message.body_status, "value", message.body_status)
    return mine or status == "ready"


def read(messages: Iterable[Any], me: set[str]) -> list[Exchange]:
    """Every asset the messages (oldest first) name, in the order they first do. ``me``: every id this machine's
    person is known by. A named asset that is attached to any other message was given there too."""
    from flow_sdk.stream_inbox.trust import held  # noqa: PLC0415

    found: dict[str, Exchange] = {}
    given: dict[str, list[Shared]] = defaultdict(list)
    for message in messages:
        mine = str(message.sender_id or "") in me
        person = ExchangePerson(id=str(message.sender_id or ""), name=str(message.sender_name or ""), me=mine)
        attached, waits = message.asset_typeids() if _arrived(message, mine) else [], held(message)
        for typeid in attached:
            given[typeid].append(Shared(str(message.id), person, typeid, held=waits))
        for kind in _VALUES:
            value = _value(message, kind)
            if value is None or (kind == ASSET_SHARE_TYPE and not _gives_what_it_says(value, attached)):
                continue
            before = given[value.asset.typeid]
            x = found.setdefault(
                value.asset.typeid,
                Exchange(asset=value.asset, message_id=before[0].message_id if before else str(message.id), shares=before),
            )
            if kind == ASSET_NEED_TYPE:
                x.needed = True
            elif kind == ASSET_REQUEST_TYPE:
                x.requests["me" if mine else person.id] = person
            else:
                x.shares[:] = [s for s in x.shares if s.message_id != str(message.id)]
                x.shares.append(Shared(str(message.id), person, value.sent, tuple(value.needs), waits))
    return list(found.values())


def line_of(x: Exchange, facts: Facts, others: Iterable[str] = ()) -> AssetExchangeLine:
    """The line for one asset. ``others``: the names of everyone else in the conversation."""
    waiting = x.waiting(here=bool(facts.local))
    share = x.share
    state, source, source_name = "not_found", "", ""
    if facts.on_hub:
        source, source_name = "hub", facts.published_by
    elif share is not None:
        source, source_name = "conversation", share.by.name
    if facts.installing:
        state = "installing"
    elif facts.local:
        state = "available"
    elif facts.failure:
        state = "failed"
    elif facts.asking_hub:
        state = "checking"
    elif source:
        state = "install"
    elif any(p.me for p in waiting):
        state = "requested"
    return AssetExchangeLine(
        asset=x.asset,
        needed=x.needed,
        message_id=x.message_id,
        state=state,
        local=facts.local,
        source=source,
        source_name=source_name,
        removable=facts.removable,
        requesters=waiting,
        sent_to=[n for n in others if n] if state == "requested" else [],
        shared_with=[p.name for p in x.requests.values() if not p.me] if any(s.by.me for s in x.shares) else [],
        reason=facts.failure if state == "failed" else "",
    )
