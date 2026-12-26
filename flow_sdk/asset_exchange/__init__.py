"""Assets passing between the people of a conversation: need, request, share, install, remove — for any asset.

``Conversation.assets`` is the way in (:class:`~flow_sdk.asset_exchange.exchange.AssetExchange`). The people's side is
ordinary messages (``asset_exchange_spec``), read by :mod:`.reading`; this machine's side is what is here
(:mod:`.possession`), what the hub offers (:mod:`.hub`) and the one installer and remover every received asset goes
through (``app/actions/message_attachment_action``).

It knows nothing of what an asset is used for: no module here may import the conversation apps.
"""

from flow_sdk.asset_exchange.exchange import AssetExchange, ExchangeRefused, share_arrived

__all__ = ["AssetExchange", "ExchangeRefused", "share_arrived"]
