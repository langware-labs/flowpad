"""``flow channels ...`` — find and send on a channel by its NAME (``linkedin``, ``whatsapp``, ``gmail``).

A thin HTTP caller, like ``flow source``: the backend's ``data_source/pick`` resolves the channel to the
one source to use (or refuses: ``NO_CHANNEL`` / ``AMBIGUOUS_SOURCE`` / ``CHANNEL_BROKEN``), then that
source's own ``sync`` / ``items`` / ``send`` actions do the work. A channel that can only be read
refuses the send itself.

    flow channels list
    flow channels find <channel> [text] [--since 7d] [--limit 20] [--source ID] [--no-sync]
    flow channels send <channel> --to WHO | --thread K --text MSG [--subject S] [--source ID]

Same envelope as every ``flow`` command: ``{"ok": true, ...}`` on stdout, or
``{"ok": false, "error_code", "error"}`` on stderr with a non-zero exit.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, NoReturn, Optional

import typer
from typing_extensions import Annotated

from flow_sdk.cli.commands._common import fail, ok, post_graph_json, rows_of
from flow_sdk.cli.commands.record_cmd import _parse_time_window
from flow_sdk.cli.commands.source_cmd import _get, _source_action, _url

channels_app = typer.Typer(name="channels", help="Find and send messages on a channel by its name (linkedin, whatsapp, gmail …).", add_completion=False, no_args_is_help=True)

EXIT_REFUSED = 8

SourceOpt = Annotated[str, typer.Option("--source", help="The data source to use when the channel has several (`flow channels list`).")]


def _refused(status: int, body: dict) -> NoReturn:
    data = body.get("data") or {}
    fail(EXIT_REFUSED, str(data.get("error_code") or "ACTION_FAILED"), str(body.get("message") or f"HTTP {status}"), {"sources": data.get("sources") or []})


def pick(channel: str, source_id: str, *, sending: bool = False) -> str:
    """The id of the one source to use on *channel*; the backend refuses when it cannot tell."""
    answer = post_graph_json(_url("data_source/pick"), {"channel": channel, "source_id": source_id, "sending": sending}, on_error=_refused)
    picked = str(answer["source"]["source_id"])
    # Picked though parked: a park that ends on the page (a sign-in there). A find reads first anyway; a send
    # reads first here, so it goes out through the page as it is now and never on a verdict from days ago.
    if sending and answer["source"].get("health") == "config_error" and not source_id:
        _source_action(picked, "sync", timeout=600)
    return picked


@channels_app.command("list", help="Every channel set up here, with its sources and their health.")
def list_channels() -> None:
    by: dict[str, list[dict]] = {}
    for r in rows_of(_get("data_source")):
        if isinstance(r, dict) and r.get("channel"):
            by.setdefault(str(r["channel"]), []).append({k: r.get(k) for k in ("id", "name", "provider", "status", "health", "error_detail")})
    ok({"channels": [{"channel": c, "sources": s} for c, s in sorted(by.items())]})


@channels_app.command("find", help="Pull new messages from the channel, then the ones whose text, title or sender contains TEXT (no TEXT: the newest), newest first.")
def find(
    channel: str,
    text: Annotated[str, typer.Argument(help="What to look for: a name, a word. Leave out for the newest messages.")] = "",
    since: Annotated[str, typer.Option("--since", help="How far back: 1h, 12h, 1d, 7d, 1w, 1m, or all.")] = "7d",
    limit: Annotated[int, typer.Option("--limit")] = 20,
    source: SourceOpt = "",
    no_sync: Annotated[bool, typer.Option("--no-sync", help="Search what is already pulled; skip the sync.")] = False,
) -> None:
    try:
        window = _parse_time_window(since)
    except ValueError as e:
        fail(2, "INVALID_ARG", str(e))
    floor = "" if window is None else (datetime.now(timezone.utc) - timedelta(seconds=window)).isoformat()
    source_id = pick(channel, source)
    report = None if no_sync else _source_action(source_id, "sync", timeout=600)
    found = _source_action(source_id, "items", {"text": text, "since": floor, "limit": limit})
    ok({"source_id": source_id, "sync": report, "items": (found or {}).get("items", [])})


@channels_app.command("send", help="Send one message on the channel. Sends once; an unconfirmed send is reported, never retried.")
def send(
    channel: str,
    to: Annotated[str, typer.Option("--to", help="Who: what the channel addresses (a profile URL, address, chat or channel id).")] = "",
    text: Annotated[str, typer.Option("--text", help="The message, exactly as it goes out.")] = "",
    thread: Annotated[str, typer.Option("--thread", help="The thread to post into (a found item's thread_key).")] = "",
    subject: Annotated[str, typer.Option("--subject")] = "",
    file: Annotated[Optional[list[str]], typer.Option("--file", help="A file to attach; repeat for several. Needs --thread (a thread you already have a conversation on); the channel refuses what it cannot take.")] = None,
    source: SourceOpt = "",
) -> None:
    files = file or []
    if not (text.strip() or files):
        fail(2, "INVALID_ARG", "give --text (or --file)")
    if not (to.strip() or thread.strip()):
        fail(2, "INVALID_ARG", "give --to or --thread")
    source_id = pick(channel, source, sending=True)
    # Reflect onto the conversation reply path when the thread already has a conversation here: it
    # handles files, quoting and the channel's capability check — the send path `conversation reply`
    # uses. A cold `--to` (no conversation yet) stays on the source `send`, the one path that can
    # address a recipient never heard from.
    cid = _conversation_for(source_id, thread, channel) if thread.strip() else ""
    if files and not cid:
        fail(EXIT_REFUSED, "NO_CONVERSATION", "a file sends through an existing conversation: reply with --thread to a message you already have (flow channels find), or send without --file")
    if cid:
        from flow_sdk.cli.commands.conversation_cmd import post_channel_reply  # noqa: PLC0415
        # Wait for the channel's answer, as the cold path below does: "accepted" is not "sent".
        sent = post_channel_reply(cid, text, files, wait=True)
        ok({"source_id": source_id, "conversation_id": cid, "sent": sent})
        return
    sent = _source_action(source_id, "send", {"to": to, "text": text, "thread_key": thread, "subject": subject}, timeout=300)
    ok({"source_id": source_id, "sent": sent})


def _conversation_for(source_id: str, thread: str, channel: str) -> str:
    """The conversation a thread already has here, or ""."""
    answer = post_graph_json(_url("conversation-for-thread"), {"data_source_id": source_id, "thread_key": thread, "channel": channel}, on_error=lambda *_: None)
    return str((answer or {}).get("conversation_id") or "")


def _own_number(identities: Any) -> str:
    """The channel's own phone number among its account identities (the agent driver's ``phone_of`` rule), or ""."""
    for value in identities or ():
        text = str(value or "").strip()
        digits = "".join(c for c in text if c.isdigit())
        if 7 <= len(digits) <= 15 and not any(c.isalpha() for c in text):
            return digits
    return ""


@channels_app.command("check", help="Prove the channel end to end: read it, send one note to its own account, and read that note back.")
def check(channel: str, source: SourceOpt = "") -> None:
    """Read → send to self → read back. The send goes only to the channel's OWN account (WhatsApp's
    "message yourself" chat), so a check reaches no one else. A channel without its own number to send
    to reports the read alone. Stops at the first step that fails."""
    from flow_sdk.cli.commands.conversation_cmd import post_channel_reply  # noqa: PLC0415

    source_id = pick(channel, source)
    steps: dict[str, Any] = {}

    def done(failed: str = "") -> None:
        if failed:
            fail(EXIT_REFUSED, "CHECK_FAILED", f"{failed}: {steps[failed]['why']}", {"source_id": source_id, "steps": steps})
        ok({"source_id": source_id, "steps": steps})

    read = _source_action(source_id, "sync", timeout=600) or {}
    steps["read"] = {"ok": read.get("health") == "ok", "why": read.get("error_detail") or "", "created": read.get("created"), "updated": read.get("updated")}
    if not steps["read"]["ok"]:
        return done("read")
    row = next((r for r in rows_of(_get("data_source")) if isinstance(r, dict) and str(r.get("id")) == source_id), {})
    own = _own_number(row.get("account_identities"))
    if not own:
        steps["send"] = {"ok": None, "why": "this channel has no number of its own to send a check to"}
        return done()
    marker = f"Flowpad channel check {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
    note = f"{marker}\n- read ok\n- this note is the send"
    cid = _conversation_for(source_id, own, channel)
    try:
        sent = post_channel_reply(cid, note, [], wait=True) if cid else _source_action(source_id, "send", {"to": own, "text": note, "thread_key": own, "subject": ""}, timeout=300)
    except SystemExit:  # the refusal was already printed by the send's own error
        steps["send"] = {"ok": False, "why": "the channel did not send the check (see the error above)", "to": own}
        return done("send")
    steps["send"] = {"ok": True, "why": "", "to": own, "answer": sent}

    def find() -> list:
        return (_source_action(source_id, "items", {"text": marker, "since": "", "limit": 5}) or {}).get("items") or []

    hits = find()
    if not hits:
        _source_action(source_id, "sync", timeout=600)
        hits = find()
    steps["read_back"] = {"ok": bool(hits), "why": "" if hits else "the note was sent but the reader did not find it", "ids": [h.get("id") for h in hits]}
    done("" if hits else "read_back")
