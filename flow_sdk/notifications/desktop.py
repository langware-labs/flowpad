"""Desktop notification service — the ONE authoritative emit.

The generic Layer-1 surface: banner + attention (dock bounce / taskbar flash)
+ in-app toast, drawn by the Electron shell / renderer from a single opaque
payload. It knows nothing about any feature domain — message arrival, a
completed process, a feed entry, … each flatten their domain into this call
(the Layer-2 consumers), and the renderer draws every payload identically.

Every emit path — the automatic message/invitation triggers AND the explicit
``desktop-notify`` action — converges here, so the payload contract is
normalized in exactly one place.
"""

from __future__ import annotations

from typing import Optional

from flow_sdk.notifications.ui_command import broadcast_ui_command


def build_desktop_payload(
    *,
    title: str,
    body: str,
    icon: Optional[str] = None,
    click_target: Optional[dict] = None,
    attention: bool = True,
    level: Optional[str] = None,
    about: Optional[dict] = None,
) -> dict:
    """Normalize the generic desktop-notification payload — the single shape the
    renderer reads:

    * ``title`` / ``body`` — OS banner + in-app toast text.
    * ``icon`` — optional toast icon name (OS banner uses the app icon).
    * ``click_target`` — where a click navigates: a dock pointer
      ``{"view_type": ..., "pointer": ..., "options": ...}``. A structured
      pointer, never a URL (the FE builds the URL — no backend URLs in the FE).
    * ``attention`` — dock bounce (macOS) / taskbar flash (Linux/Win); the shell
      suppresses it while the window is focused. Omitted from the payload when
      true (the renderer's default), emitted only to turn it off.
    * ``level`` — ``warning`` / ``error`` for a notification that says something
      did NOT happen: it is kept in the footer warnings list, not only toasted.
      Omitted means ``info``.
    * ``about`` — what it is about: ``{"kind": ..., <ids>}``. The window draws the widget registered for that
      kind in it (``ui/src/notifications/widget-registry.ts``). Said by a message's arrival and nothing else.

    The OS *badge count* is intentionally NOT part of this payload — it is state,
    reflected from ``StreamInboxManager.unread`` via the entity channel.
    """
    payload: dict = {"title": title, "body": body}
    if icon:
        payload["icon"] = icon
    if click_target:
        payload["click_target"] = click_target
    if not attention:
        payload["attention"] = False
    if level and level != "info":
        payload["level"] = level
    if about:
        payload["about"] = about
    return payload


async def notify_desktop(
    notify_type: str,
    *,
    title: str,
    body: str,
    icon: Optional[str] = None,
    click_target: Optional[dict] = None,
    attention: bool = True,
    level: Optional[str] = None,
    about: Optional[dict] = None,
) -> None:
    """Fire a desktop notification on every connected window.

    ``notify_type`` is a tag ("message" | "invitation" | "process_complete" | …)
    for the consumer's own bookkeeping — never a rendering dispatch.
    """
    await broadcast_ui_command(
        "desktop_notify",
        notify_type=notify_type,
        info=build_desktop_payload(
            title=title, body=body, icon=icon, click_target=click_target, attention=attention, level=level, about=about
        ),
    )


async def notify_message_arrival(
    conversation_id: str,
    message_id: str,
    *,
    sender_name: str = "",
    text: str = "",
    fallback: str = "",
    mentioned: bool = False,
) -> None:
    """The one notification Flowpad raises for communication: a message arrived in a conversation.
    Results and next steps are messages; their arrival is announced here and nowhere else. The click
    opens the same ``/conversation/<id>/message/<id>`` pointer an in-app bubble click does. ``mentioned``: the
    message tags the person this computer belongs to -- the title says so; it is still the one notification. In a
    channel that opens on its app the click opens the conversation, so its app and not the message. It says which
    message it is ``about``, so the conversation's app may put its buttons there."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
    from flow_sdk.contacts.identity import shown_name  # noqa: PLC0415
    from flow_sdk.notifications.should_notify import should_notify  # noqa: PLC0415

    message = await FlowMessage.get_by_id(message_id)
    if message is None or not await should_notify(message):
        return
    flat = " ".join((text or "").split())
    # What an automation wrote carries the id of the person it ran for: it is announced as the automation.
    sender_name = message.automation.line if message.automation else await shown_name(message.sender, sender_name)
    preview = (flat if len(flat) <= 80 else flat[:77] + "...") or fallback
    conversation = await Conversation.get_by_id(conversation_id)
    on_app = conversation is not None and conversation.channel_spec.opens_on_app
    await notify_desktop(
        "message",
        title=f"{sender_name or 'Someone'} mentioned you" if mentioned else sender_name or "New message",
        body=preview,
        click_target={
            "view_type": "conversation",
            "pointer": conversation_id if on_app else f"{conversation_id}/message/{message_id}",
        },
        about={"kind": "conversation.message", "conversation": conversation_id, "message": message_id},
    )


async def notify_desktop_raw(notify_type: str, info: dict) -> None:
    """Emit a desktop notification from an ALREADY-ASSEMBLED payload.

    The entry point for the explicit ``desktop-notify`` action, whose caller
    (frontend / agent) supplies the generic payload directly. Routed through
    :func:`build_desktop_payload` so an external payload is normalized by the
    same contract as an internal :func:`notify_desktop` call -- but for ``about``: buttons in a notice come with a
    message's arrival only.
    """
    await notify_desktop(
        notify_type,
        title=info.get("title") or "",
        body=info.get("body") or "",
        icon=info.get("icon"),
        click_target=info.get("click_target"),
        attention=info.get("attention", True),
        level=info.get("level"),
    )
