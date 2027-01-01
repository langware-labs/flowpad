"""``MessageShareConfig`` — how a message's body bundle is packed for its receivers.

Kept on the ``FlowMessage`` this machine sends, so every upload of its body — the send's own, an explicit
``upload_body``, an outbox retry — packs the same bundle.
"""

from __future__ import annotations

from flow_sdk.schema.data_spec.spec import DataSpec


class MessageShareConfig(DataSpec):
    #: ``copy`` | ``git`` | ``both`` (``TransferMode``). ``pack_bundle`` validates it.
    transfer_mode: str = "copy"
    #: The receiver gets a favorite for the asset when they install it.
    create_bookmark: bool = False
