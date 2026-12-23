"""Unit tests for the bridge's prompt auto-run discriminator.

``_has_prompt_attachment`` is the pre-check the hub bridge uses to decide
whether an inbound FlowMessage carries a runnable prompt — and, paired with
``body_status``, whether to auto-run it now or defer until the body is READY
(the fix for the ``prompt/image.png`` relative-path bug). It must agree on both
the hub wire shape (list of dicts) and the local model shape (Attachment
instances).
"""
import pytest

from flow_sdk.builtin.flow_message import Attachment, AttachmentType
from flow_sdk.cloud_client.hub_bridge import _has_prompt_attachment


def test_inline_or_file_prompt_attachment_dict():
    assert _has_prompt_attachment([{"attachment_type": "prompt", "data": "prompt/image.png"}])
    assert _has_prompt_attachment([{"attachment_type": "prompt", "data": "do the thing"}])


def test_prompt_typeid_attachment_dict():
    assert _has_prompt_attachment([
        {"attachment_type": "type_id", "data": "prompt-98c2a74c-2f5f-4d2d-b090-e2df1d8184f1"},
    ])


def test_local_attachment_model_shape():
    atts = [
        Attachment(attachment_type=AttachmentType.TYPE_ID, data="conversation-abc"),
        Attachment(attachment_type=AttachmentType.PROMPT, data="prompt/photo.jpeg"),
    ]
    assert _has_prompt_attachment(atts)


def test_no_prompt_attachment():
    assert not _has_prompt_attachment(None)
    assert not _has_prompt_attachment([])
    assert not _has_prompt_attachment([
        {"attachment_type": "type_id", "data": "conversation-abc"},
        {"attachment_type": "file", "data": "data/report.pdf"},
    ])
    # A non-prompt TYPE_ID whose id happens to contain a dash must not match.
    assert not _has_prompt_attachment([
        {"attachment_type": "type_id", "data": "markdown-1234-5678"},
    ])


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_hub_bridge_serializes_inbound_creates_per_conversation(monkeypatch):
    """Rapid hub WS CREATE ops for one conversation chain via _conv_persist_tail
    so materialization runs in arrival order without concurrent write storms."""
    import asyncio
    import uuid

    from flow_sdk.app.actions import materialize_flow_message as mfm_mod
    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.cloud_client.hub_bridge import HubWsBridge
    from flow_sdk.server.routes.bootstrap import get_or_create_local_user

    await get_or_create_local_user()
    conv = Conversation(title="bridge-burst", remote=False)
    await conv.save(notify=False)
    conv_id = conv.id
    fm_ids = [str(uuid.uuid4()) for _ in range(3)]

    active = 0
    max_active = 0
    order: list[str] = []
    orig_materialize = mfm_mod.materialize_flow_message

    async def _counting_materialize(payload, conversation_id, **kwargs):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        try:
            order.append(payload["id"])
            return await orig_materialize(payload, conversation_id, **{**kwargs, "notify": False, "remote": False})
        finally:
            active -= 1

    monkeypatch.setattr(mfm_mod, "materialize_flow_message", _counting_materialize)

    bridge = HubWsBridge()
    session_id = str(uuid.uuid4())
    for i, fid in enumerate(fm_ids):
        await bridge._handle_flow_message_op(
            "create",
            fid,
            {
                "id": fid,
                "text": f"msg-{i}",
                "conversation_id": conv_id,
                "remote_worker_session_id": session_id,
                "sender_id": "remote-user",
                "body_status": "ready",
                "sent_at": f"2026-12-23T10:00:0{i}+00:00",
            },
            conv_id,
        )

    tasks = list(bridge._inbound_persists.values())
    if tasks:
        await asyncio.gather(*tasks)

    assert max_active == 1, f"expected serialized per-conversation persist (max_active=1), got {max_active}"
    assert order == fm_ids

