"""An asset passing between people in a conversation: what the conversation needs, who asks for it, who gives it.

Three values travel on ordinary messages, each as the ``prompt_preview`` of a ``<type>-<asset id>`` TYPE_ID
attachment (as an event invitation and its answers do): ``asset_need`` (this conversation needs it),
``asset_request`` (I need it) and ``asset_share`` (here it is, its files attached to the same message). They name the
asset by its MAKER's id, so everyone speaks of the same asset whatever id a copy has on their machine.

``AssetExchangeLine`` never travels: it is what one machine shows for one asset, read from those messages and from
what is on this machine (``flow_sdk.asset_exchange``).
"""

from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import field_validator

from flow_sdk.api.api_types.identifier import is_valid_entity_id
from flow_sdk.schema.data_spec.project_manifest_spec import split_typeid
from flow_sdk.schema.data_spec.spec import DataSpec

ASSET_NEED_TYPE = "asset_need"
ASSET_REQUEST_TYPE = "asset_request"
ASSET_SHARE_TYPE = "asset_share"


def _entity_typeid(value: str) -> str:
    value = str(value or "").strip()
    if not is_valid_entity_id(split_typeid(value)[1]):
        raise ValueError(f"{value!r} does not end with an entity id")
    return value


class ExchangedAsset(DataSpec):
    """The asset everyone speaks of. What finds it on another machine: its id, else (an asset whose id comes from its
    folder's path has another one there) the place it has in a git repository, else its name when it ships with
    Flowpad."""

    spec_kind: ClassVar[str] = "message.asset"

    typeid: str
    name: str
    title: str = ""
    #: ``GitOrigin.key()`` of the folder: the same on every checkout, and it says nothing about the repository.
    origin_key: str = ""
    #: It comes with Flowpad.
    shipped: bool = False

    _check = field_validator("typeid")(_entity_typeid)

    @property
    def type(self) -> str:
        return split_typeid(self.typeid)[0]

    @property
    def id(self) -> str:
        return split_typeid(self.typeid)[1]

    @property
    def label(self) -> str:
        return self.title or self.name


class _AboutAsset(DataSpec):
    asset: ExchangedAsset
    #: The message's text is the sender's own words: it is shown as a message too. Otherwise the line says it all.
    said: bool = False


class AssetNeed(_AboutAsset):
    """This conversation needs the asset."""

    spec_kind: ClassVar[str] = "message.asset_need"


class AssetRequest(_AboutAsset):
    """The sender needs the asset and does not have it."""

    spec_kind: ClassVar[str] = "message.asset_request"


class AssetShare(_AboutAsset):
    """The asset, attached to this message with what it needs."""

    spec_kind: ClassVar[str] = "message.asset_share"

    #: The attachment that is the asset: its id on the SENDER's machine.
    sent: str
    #: What came along because the asset needs it (an agent's skills), each under its own attachment.
    needs: list[ExchangedAsset] = []

    _check = field_validator("sent")(_entity_typeid)


class ExchangePerson(DataSpec):
    spec_kind: ClassVar[str] = "asset_exchange.person"

    id: str = ""
    name: str = ""
    me: bool = False


class AssetExchangeLine(DataSpec):
    """What this machine shows for one asset of a conversation."""

    spec_kind: ClassVar[str] = "asset_exchange.line"

    asset: ExchangedAsset
    #: The conversation asked for it (``asset_need``); otherwise somebody requested or shared it.
    needed: bool = False
    #: The first message that named or brought the asset: the line stands right after it, and never moves.
    message_id: str
    state: Literal["checking", "not_found", "requested", "install", "installing", "failed", "available"]
    #: The asset on this machine, when it is here (``available``).
    local: str = ""
    #: Where Install takes it from, or took it from, and who put it there.
    source: Literal["", "hub", "conversation"] = ""
    source_name: str = ""
    #: It was installed from this conversation, so it can be removed again.
    removable: bool = False
    #: Who asked for it and has no answer yet.
    requesters: list[ExchangePerson] = []
    #: Who my request went to.
    sent_to: list[str] = []
    #: Who got it from me.
    shared_with: list[str] = []
    #: Why the last install failed.
    reason: str = ""


__all__ = [
    "ASSET_NEED_TYPE",
    "ASSET_REQUEST_TYPE",
    "ASSET_SHARE_TYPE",
    "AssetExchangeLine",
    "AssetNeed",
    "AssetRequest",
    "AssetShare",
    "ExchangePerson",
    "ExchangedAsset",
]
