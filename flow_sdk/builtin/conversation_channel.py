"""The channels a conversation can have, and the one lookup from a name to its ``ChannelSpec``.

``flowpad`` is Flowpad's own chat — the app's transport, declared here beside the conversation it
belongs to rather than as a data driver (there is nothing to poll: native messages arrive live
through the hub mirror). Every other channel is a data source's, and its title and glyph come from
that driver's manifest, so provider facts stay in the provider's asset folder.
"""
from __future__ import annotations

from flow_sdk.fs_store.schema_registry import humanize_type
from flow_sdk.schema.data_spec.channel_spec import ChannelSpec, ChannelTransport
from flow_sdk.sources.capabilities import Threads
from flow_sdk.sources.families import channel_class

FLOWPAD = ChannelSpec(
    name="flowpad",
    title="Flowpad",
    icon_name="MessageSquare",
    chip=False,
    home=True,
    transport=ChannelTransport.FLOWPAD,
    accepts_attachments=True,
    # A native reply quotes the message it answers AND joins the thread rooted at it.
    replies=True,
    quotes=True,
    needs_cloud_login=True,
    hosts_sessions=True,
)

#: A person's Chat API exchange with an agent, which the hub keeps in their StreamInbox: it is read there, wearing the
#: channel's chip, and answered through the Chat API itself -- no reply goes out from the StreamInbox.
CHAT_API = ChannelSpec(
    name="chat_api",
    title="Chat API",
    icon_name="Braces",
    transport=ChannelTransport.FLOWPAD,
    needs_cloud_login=True,
)

#: A diagnosis Flowpad runs for a warning or an error (Diagnose & fix): one channel for the diagnosis and, once
#: reported, the help desk answering in the same conversation. Flowpad's own transport; it wears a chip so the
#: stream inbox can be narrowed to it. ``home``: a desk's help desk source adopts its copy like any native chat.
DIAGNOSIS = ChannelSpec(
    name="diagnosis",
    title="Diagnosis",
    icon_name="Stethoscope",
    home=True,
    transport=ChannelTransport.FLOWPAD,
    accepts_attachments=True,
    replies=True,
    quotes=True,
    needs_cloud_login=True,
    app="conversation-diagnosis",
)

#: What Flowpad's automations answer (the Daily usage summary): one private conversation per automation, its
#: runs posted as messages. Local only -- nothing here goes to the hub.
AUTOMATIONS = ChannelSpec(
    name="automations",
    title="Automations",
    icon_name="Zap",
    home=True,
    transport=ChannelTransport.FLOWPAD,
    accepts_attachments=True,
    app="conversation-automations",
)

#: Remote control: the owner talking to the Flowpad Assistant on this machine from another device
#: (``core/compute/remote_control_chat``). One conversation per machine, so everything done remotely is read
#: here. Local only -- this row never goes to the hub.
REMOTE_CONTROL = ChannelSpec(
    name="remote_control",
    title="Remote control",
    icon_name="Cast",
    home=True,
    transport=ChannelTransport.FLOWPAD,
)

#: The channel every conversation is born with.
HOME_CHANNEL = FLOWPAD.name

def channel_spec(name: str | None, provider: str | None = None) -> ChannelSpec:
    """The spec for channel ``name``: a built-in, else a data source channel described by the
    driver behind it — ``provider`` when the conversation names one (two drivers can speak one
    channel), else the driver registered under the channel's name (``DataDriver.loaded`` is a
    registry lookup — safe on a serialization path), else a bare source channel titled from its
    name. What the channel can do — files, replies, quotes, reactions, actions — is read off the driver's class."""
    key = (name or "").strip() or HOME_CHANNEL
    if key == HOME_CHANNEL:
        return FLOWPAD
    if key == CHAT_API.name:
        return CHAT_API
    if key == DIAGNOSIS.name:
        return DIAGNOSIS
    if key == AUTOMATIONS.name:
        return AUTOMATIONS
    if key == REMOTE_CONTROL.name:
        return REMOTE_CONTROL
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415 — builtin must not import drivers at load
    from flow_sdk.sources.protocols import InviteAnswering, Reacting, actions_of  # noqa: PLC0415

    driver = (DataDriver.loaded(provider) if provider else None) or DataDriver.loaded(key)
    cls = getattr(driver, "cls", None)
    caps = channel.capabilities if (channel := channel_class(cls)) is not None else None
    return ChannelSpec(
        name=key,
        # A driver in a group is one way to that channel ("Flow — no setup" is a way to WhatsApp): the channel is
        # titled by its group, never by the way's own title.
        title=str(getattr(driver, "group", "") or getattr(driver, "title", "") or "") or humanize_type(key),
        icon_name=str(getattr(driver, "icon_name", "") or ""),
        accepts_attachments=caps is not None and bool(caps.files_out.kinds),
        replies=caps is not None and caps.reply,
        quotes=caps is not None and caps.threads is Threads.QUOTE,
        reacts=isinstance(cls, type) and issubclass(cls, Reacting),
        answers_invites=isinstance(cls, type) and issubclass(cls, InviteAnswering),
        people=caps.people.value if caps is not None else "none",
        actions=list(actions_of(cls)),
        # A channel with verdicts is one people decide things in: what each decided is shown beside it.
        app="conversation-actions" if any(a.done_mark for a in actions_of(cls)) else "",
    )


__all__ = ["AUTOMATIONS", "CHAT_API", "DIAGNOSIS", "HOME_CHANNEL", "REMOTE_CONTROL", "channel_spec"]
