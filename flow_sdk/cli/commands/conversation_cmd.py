"""``flow conversation ...`` CLI subgroup.

A thin HTTP caller over the SAME local-server REST actions the UI's TS SDK
hits — no business logic lives here (mirrors ``flow record``). Commands:

    flow conversation list                       — list conversations
    flow conversation summary <id>               — one line per message
    flow conversation show <id> [--last N] [--thread T] — full messages, oldest-first
    flow conversation message <msg-id>           — one message in full
    flow conversation send <id> <message>        — add a message (--file / --prompt / --form)
    flow conversation live-session <id>          — start (or show) the live session on the other's machine
    flow conversation new <who> <message>        — start one with an email / contact (`flow contacts find`)
    … send / new --task "<title>"                — also open a task for the person, carried by the message
                                                   (the app's "Create task" calls, repeated here in its order)
    flow conversation attach <id> <target> <msg> — add a message + attachment
    flow conversation asset <verb> <id> [<asset>] — need / request / share / install / remove an asset, or list them

``attach`` auto-detects ``<target>``: a ``<type>-<uuid>`` TypeId becomes an
entity reference (validated to exist via the graph GET); anything else is a
file path (validated to exist on disk) and uploaded as a multipart file.

Every id argument takes the bare uuid OR the TypeId the UI hands out
(``conversation-<uuid>`` / ``conversation/<uuid>``, ``flow_message-<uuid>``).

Every command emits the standard parseable envelope (``ok``/``fail`` from
``_common``): success → ``{"ok": true, ...}`` on stdout, failure →
``{"ok": false, "error_code", "error"}`` on stderr + non-zero exit.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import NoReturn, Optional

import requests
import typer
from typing_extensions import Annotated

from flow_sdk._compat import StrEnum
from flow_sdk.builtin.remote_worker_session import ReplyPolicy
from flow_sdk.cli.commands._common import HUB_REFLECT
from flow_sdk.cli.commands._common import (
    bad_response_message as _bad_response_message,
)
from flow_sdk.cli.commands._common import (
    current_process_id as _current_process_id,
)
from flow_sdk.cli.commands._common import (
    discover_port as _discover_port,
)
from flow_sdk.cli.commands._common import (
    fail as _fail,
)
from flow_sdk.cli.commands._common import (
    graph_url as _graph_url,
)
from flow_sdk.cli.commands._common import (
    local_get as _local_get,
)
from flow_sdk.cli.commands._common import (
    local_post as _local_post,
)
from flow_sdk.cli.commands._common import (
    ok as _ok,
)
from flow_sdk.schema.data_spec.channel_spec import ChannelTransport
from flow_sdk.schema.data_spec.task_spec import TASK_OUTCOMES

conversation_app = typer.Typer(
    name="conversation",
    help="List, read, summarize, and add messages to Flowpad conversations.",
    add_completion=False,
    no_args_is_help=True,
)


EXIT_OK = 0
EXIT_INVALID_ARG = 2
EXIT_NOT_FOUND = 4
EXIT_CONNECTION_ERROR = 5
EXIT_ACTION_FAILED = 7

_CONV_ID_HELP = "Conversation id: the bare uuid or its TypeId (conversation-<uuid> / conversation/<uuid>)."
_MSG_ID_HELP = "Message id: the bare uuid or its TypeId (flow_message-<uuid>)."
_SIGN_IN_FIRST = "Not signed in to Flowpad: sign in (`flow auth login`) and retry."


def _post_json(
    url: str,
    payload: Optional[dict],
    *,
    timeout: int = 30,
    not_found_hint: Optional[str] = None,
    files: Optional[list] = None,
    hub: bool = False,
) -> dict:
    """POST JSON to a graph endpoint and return its ``data`` envelope. With ``files`` the
    same payload goes multipart instead, a list or dict field (a form attachment) as its JSON text.
    ``hub`` asks the hub's action of that name, through this instance (``HUB_REFLECT``).

    Transport / parse / non-SUCCESS responses route through ``_fail`` (which
    exits). A 404 maps to ``EXIT_NOT_FOUND`` with ``not_found_hint`` when given.
    """
    if files:
        data = {k: json.dumps(v) if isinstance(v, (list, dict)) else str(v) for k, v in (payload or {}).items()}
        request = {"data": data, "files": files, "timeout": max(timeout, 60)}
    else:
        request = {"json": payload or {}, "timeout": timeout}
    if hub:
        request["headers"] = HUB_REFLECT
    try:
        resp = _local_post(url, **request)
    except requests.exceptions.RequestException as e:
        _fail(EXIT_CONNECTION_ERROR, "CONNECTION_ERROR", f"Cannot reach Flowpad server at {url}: {e}")
        raise  # unreachable
    return _envelope(resp, not_found_hint=not_found_hint)


def _read_files(paths: list[str]) -> list[tuple[str, tuple[str, bytes]]]:
    """``paths`` as multipart ``files`` parts; a missing or unreadable file stops before anything is sent."""
    parts = []
    for raw in paths:
        path = os.path.expanduser(raw)
        try:
            with open(path, "rb") as fh:
                parts.append(("files", (os.path.basename(path), fh.read())))
        except OSError as e:
            _fail(EXIT_INVALID_ARG, "INVALID_ARG", f"Cannot read file {raw}: {e.strerror or e}")
    return parts


def _envelope(resp: "requests.Response", *, not_found_hint: Optional[str] = None) -> dict:
    """Parse a graph-API response, mapping it onto the CLI's stable exit codes."""
    try:
        body = resp.json()
    except ValueError:
        _fail(EXIT_CONNECTION_ERROR, "CONNECTION_ERROR", _bad_response_message(resp))
        raise  # unreachable
    if resp.status_code == 404 and not_found_hint is not None:
        _fail(EXIT_NOT_FOUND, "NOT_FOUND", not_found_hint)
    if resp.status_code != 200 or body.get("status") != "SUCCESS":
        _fail(
            EXIT_ACTION_FAILED,
            str(body.get("error_code") or "ACTION_FAILED"),
            str(body.get("message") or body.get("error") or f"HTTP {resp.status_code}"),
        )
    return body.get("data") or {}


def _bare_id(value: str, expected_type: str, label: str) -> str:
    """The uuid out of ``value`` — a bare uuid, or a TypeId of ``expected_type``
    in either the wire form (``<type>-<uuid>``) or the URL form the UI pastes
    (``<type>/<uuid>``). A TypeId of another type is refused rather than read
    as the wrong entity."""
    raw = (value or "").strip()
    if not raw:
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", f"{label} is required")
    tid = _entity_typeid_or_none(raw.replace("/", "-", 1))
    if tid is None:
        return raw
    if tid.type != expected_type:
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", f"{label} must be a {expected_type}, got {tid.type}")
    return tid.id


def _conversation_id(value: str) -> str:
    return _bare_id(value, "conversation", "conversation_id")


def _message_id(value: str) -> str:
    return _bare_id(value, "flow_message", "message_id")


def _thread_ref(value: str) -> str:
    """A thread named by its id or by a message in it — either TypeId form, or bare."""
    tid = _entity_typeid_or_none((value or "").strip().replace("/", "-", 1))
    if tid is not None and tid.type in ("message_thread", "flow_message"):
        return tid.id
    return _bare_id(value, "message_thread", "thread")


def _conv_summary_row(conv: dict) -> dict:
    """Trim a full conversation dump down to the fields ``list`` reports."""
    parts = [
        {
            "name": p.get("name"),
            "email": p.get("email"),
            "user_id": p.get("user_id"),
            "roles": p.get("roles", []),
        }
        for p in (conv.get("members") or [])
    ]
    return {
        "id": conv.get("id"),
        "title": conv.get("title"),
        "kind": conv.get("kind"),
        "message_count": conv.get("message_count"),
        "members": parts,
        "created_at": conv.get("created_at"),
        "updated_at": conv.get("modified_at") or conv.get("updated_at"),
    }


@conversation_app.command(
    "list",
    help="List the current user's conversations (title, members, message count).",
)
def list_conversations() -> None:
    url = _graph_url(_discover_port(), "conversation-list")
    data = _post_json(url, {})
    convs = [_conv_summary_row(c) for c in (data.get("conversations") or [])]
    _ok(
        {
            "total": len(convs),
            "conversations": convs,
            # Surfaced so a one-shot CLI run can tell a degraded (offline / not
            # logged-in) snapshot apart from a fully-synced one.
            "hub_reachable": data.get("hub_reachable"),
            "auth_required": data.get("auth_required"),
        }
    )


@conversation_app.command(
    "summary",
    help=(
        "Print a plain-text summary (header + one line per message, cut to 80 chars) of a "
        "conversation. Use `show` to read the messages in full."
    ),
)
def summary_conversation(
    conversation_id: Annotated[str, typer.Argument(help=_CONV_ID_HELP)],
) -> None:
    cid = _conversation_id(conversation_id)
    url = _graph_url(_discover_port(), "conversation-summary")
    data = _post_json(url, {"conversation_id": cid}, not_found_hint=f"Conversation not found: {cid}")
    _ok({"conversation_id": cid, "summary": data.get("summary") or ""})


def _form_attachment_line(a: dict, previous: Optional[dict] = None) -> Optional[str]:
    """A form or its answers, as an agent reads them — ``None`` for any other attachment.
    ``previous`` maps a form id to its earlier answers in this conversation (oldest first), so an
    answer's changed fields are derived here, not read from the message."""
    from flow_sdk.schema.data_spec.message_form_spec import (  # noqa: PLC0415
        answers_in,
        answers_line,
        form_in,
        form_summary,
    )

    raw = [{"attachment_type": a.get("type"), "data": a.get("data"), "prompt_preview": a.get("prompt_preview")}]
    form = form_in(raw)
    if form is not None:
        asks = ", ".join(
            f"{f.id}:{f.type}" + (f"={f.default}" if f.default is not None else "" if f.optional else "=?")
            for f in form.fields
        )
        return f"  📋 form {form.form_id}: {form_summary(form)} — {asks}"
    answers = answers_in(raw)
    if answers is not None:
        changed = None
        if previous is not None:
            before = previous.get(answers.form_id)
            keys = [*answers.values, *(k for k in before or {} if k not in answers.values)]
            changed = [k for k in keys if before is not None and before.get(k) != answers.values.get(k)]
            previous[answers.form_id] = answers.values
        return f"  ✅ answers to form {answers.form_id}: {answers_line(None, answers, changed)}"
    return None


def _render_message(m: dict, previous: Optional[dict] = None) -> str:
    """One message as an agent reads it: a header line, the full text, then
    one line per attachment saying where its bytes are — or that they are not
    on this machine yet."""
    status = m.get("delivery_status") or ""
    if m.get("from") == "them":
        status = "read" if m.get("is_read") else "unread"
    head = f"── {m.get('ts') or '?'} · {m.get('sender')} ({m.get('from')}) · {status} · msg {m.get('id')}"
    if m.get("reply_to_id"):
        head += f" · reply to {m['reply_to_id']}"
    if m.get("thread_id"):
        head += f" · 🧵 {m.get('thread_title') or m['thread_id']}"
    lines = [head]
    text = (m.get("text") or "").rstrip()
    lines.append(text if text else "(no text)")
    for a in m.get("attachments") or []:
        where = a.get("local_path") or ("(not on this machine — body not downloaded)" if not a.get("available") else "")
        form_line = _form_attachment_line(a, previous)
        if form_line:
            lines.append(form_line)
            continue
        desc = f"  📎 {a.get('type')}: {a.get('data')}"
        if a.get("prompt_preview"):
            desc += f" — {' '.join(a['prompt_preview'].split())[:200]}"
        lines.append(f"{desc}  {where}".rstrip())
    return "\n".join(lines)


def _render_transcript(data: dict) -> str:
    people = ", ".join(data.get("members") or [])
    shown, total = len(data.get("messages") or []), data.get("message_count")
    lines = [
        f"Conversation: {data.get('title') or '(untitled)'}  [conversation-{data.get('id')}]",
        f"Participants: {people or '(none)'}",
    ]
    threads = data.get("threads") or []
    if threads:
        lines.append("Threads:")
        lines.extend(
            f"  {'▶ ' if t['id'] == data.get('thread_id') else ''}🧵 {t.get('title') or '(untitled)'} · "
            f"{t.get('message_count', 0)} messages · {t.get('channel')} · thread {t['id']}"
            for t in threads
        )
    tasks = data.get("open_tasks") or []
    if tasks:
        # Where an agent learns the conversation has work open, and the id every task change names.
        lines.append("Open tasks (a message moves one only with --task-id and --outcome / --hand-to):")
        lines.extend(
            f"  ☐ {t.get('title') or '(untitled)'} · {t.get('status')} · acts next: {t.get('acts_next') or 'nobody'} "
            f"· task {t.get('id')}"
            for t in tasks
        )
    scope = "in this thread" if data.get("thread_id") else "oldest first"
    lines += [f"Messages: showing {shown} of {total}, {scope}", ""]
    previous: dict = {}
    lines.extend(_render_message(m, previous) + "\n" for m in data.get("messages") or [])
    return "\n".join(lines).rstrip() + "\n"


@conversation_app.command(
    "show",
    help=(
        "Read a conversation in full: every message's timestamp, sender (you/them), "
        "id, complete text and attachments with their local paths. Oldest first."
    ),
)
def show_conversation(
    conversation_id: Annotated[str, typer.Argument(help=_CONV_ID_HELP)],
    last: Annotated[Optional[int], typer.Option("--last", help="Only the newest N messages.")] = None,
    since: Annotated[Optional[str], typer.Option("--since", help="Only messages at/after this ISO timestamp.")] = None,
    thread: Annotated[
        Optional[str],
        typer.Option("--thread", help="Only one thread: its id (listed in the header), or any message id in it."),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit the structured envelope instead of text.")] = False,
) -> None:
    cid = _conversation_id(conversation_id)
    if last is not None and last < 0:
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", "--last must be >= 0")
    payload: dict = {"conversation_id": cid}
    if last is not None:
        payload["last"] = last
    if since:
        payload["since"] = since
    if thread:
        payload["thread"] = _thread_ref(thread)
    url = _graph_url(_discover_port(), "conversation-transcript")
    data = _post_json(url, payload, not_found_hint=f"Conversation not found: {cid}")
    if as_json:
        _ok({"conversation_id": cid, **data})
    else:
        typer.echo(_render_transcript(data), nl=False)


@conversation_app.command(
    "message",
    help=(
        "Read one message in full: its text, attachments, and the files of its "
        "downloaded body (or a plain note that the body is not on this machine)."
    ),
)
def show_message(
    message_id: Annotated[str, typer.Argument(help=_MSG_ID_HELP)],
    as_json: Annotated[bool, typer.Option("--json", help="Emit the structured envelope instead of text.")] = False,
) -> None:
    mid = _message_id(message_id)
    url = _graph_url(_discover_port(), "conversation-message-read")
    data = _post_json(url, {"message_id": mid}, not_found_hint=f"Message not found: {mid}")
    if as_json:
        _ok({"message_id": mid, **data})
        return
    lines = [f"Conversation: conversation-{data.get('conversation_id')}"]
    if data.get("link"):
        lines.append(f"Link: {data['link']}")
    lines.append(_render_message(data))
    if data.get("unpacked_dir"):
        lines.append(f"\nBody: {data['unpacked_dir']}")
        lines.extend(f"  {f}" for f in data.get("unpacked_files") or [])
    elif data.get("attachments") and not data.get("body_downloaded"):
        lines.append("\nBody: not downloaded to this machine yet (sign in / let it sync); do not guess its content.")
    typer.echo("\n".join(lines))


def _origin_session() -> dict:
    """``{"origin_process": <id>}`` when run inside a session: the backend links that session to the
    conversation and the message (local links only — never an attachment). Empty outside one."""
    pid = _current_process_id()
    return {"origin_process": pid} if pid else {}


_ON_REPLY_HELP = (
    "Wait for the reply: when someone answers this message, this session is started if stopped and gets "
    "this prompt plus the reply. Once; cancelled after --wait (default 3d) with a message in Automations."
)
_FOLLOW_HELP = "With --on-reply: wake on every answer until --wait passes, not only the first."
_WAIT_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def _on_reply_fields(on_reply: Optional[str], wait: Optional[str]) -> dict:
    """``--on-reply`` / ``--wait`` as the send body's fields; only a session can wait."""
    if not (on_reply or "").strip():
        if wait:
            _fail(EXIT_INVALID_ARG, "INVALID_ARG", "--wait needs --on-reply")
        return {}
    if not _current_process_id():
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", "--on-reply works inside a session: it wakes that session")
    fields: dict = {"on_reply": on_reply}
    if wait:
        try:
            fields["wait_seconds"] = float(wait[:-1]) * _WAIT_UNITS[wait[-1].lower()]
        except (ValueError, KeyError, IndexError):
            _fail(EXIT_INVALID_ARG, "INVALID_ARG", f"Cannot read --wait {wait!r}. Use 30m, 2h or 3d.")
    return fields


def _add_message_url(port: int, conversation_id: str) -> str:
    return _graph_url(port, f"conversation/{conversation_id}/add_message")


def _emit_send_result(conversation_id: str, data: dict) -> None:
    delivery_status = data.get("delivery_status")
    _ok(
        {
            "conversation_id": conversation_id,
            "flow_message_id": data.get("flow_message_id") or data.get("id"),
            "message_count": data.get("message_count"),
            "delivery_status": delivery_status,
            "reply_to_id": data.get("reply_to_id"),
            "thread_root_id": data.get("thread_root_id"),
            "thread_id": data.get("thread_id"),
            # Composed offline / not logged in → saved locally, NOT delivered.
            "pending": delivery_status == "pending_send",
            "attachment": data.get("attachment") or [],
            **({"invited": data["invited"]} if data.get("invited") else {}),
            **({"waiting": data["waiting"]} if data.get("waiting") else {}),
            **({"task_id": data["task_id"]} if data.get("task_id") else {}),
            # The conversation's open tasks as they are after this message: what it left open, and on whom.
            "open_tasks": data.get("open_tasks") or [],
        }
    )


_FORM_HELP = (
    "Questions the receiver answers in place, with one Submit: JSON or @file — "
    '{"title": "...", "fields": [{"id", "label", "type", "options"?, "default"?, "optional"?, "min"?, "max"?}]}. '
    "Types: text long_text number date one many yesno buttons select file. A field without a default must be filled."
)


def _form_attachment(arg: str) -> dict:
    """``--form`` as the attachment it rides on; a bad form stops the send before anything is written."""
    from pathlib import Path  # noqa: PLC0415

    from pydantic import ValidationError  # noqa: PLC0415

    from flow_sdk.api.api_types.identifier import mint_uuid  # noqa: PLC0415
    from flow_sdk.schema.data_spec.message_form_spec import MessageForm, form_attachment  # noqa: PLC0415

    raw = arg.strip()
    try:
        if raw.startswith("@"):
            raw = Path(raw[1:]).expanduser().read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError) as e:
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", f"--form is not readable JSON: {e}")
    if not isinstance(data, dict):
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", "--form must be a JSON object")
    data.setdefault("form_id", mint_uuid())
    try:
        return form_attachment(MessageForm.model_validate(data))
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", f"--form: {problems}")


_TASK_HELP = (
    "Open a task with this title for the person the message goes to. The message carries it, so they get it "
    "in their tasks, and this conversation becomes the task's conversation. The message text is its description."
)
_TASK_OWNER_HELP = (
    "Who gets the --task when several people are in the conversation: the name, email or user id of one of them."
)
_TASK_ID_HELP = "The task this message is about, by its id: needed by --outcome and --hand-to. Never picked for you."
_OUTCOME_HELP = "What this message does to the task (--task-id). " + " ".join(
    f"{name}: {meaning}." for name, (_, meaning) in TASK_OUTCOMES.items()
) + " Without it the message changes no task."
_HAND_TO_HELP = (
    "Give the task (--task-id) to a person in this conversation: their name, email or user id. "
    "They become responsible for it and it is open for them."
)
_TASK_TITLE_TRIES = 20  # the app's own limit ("Create task" in the New conversation dialog)


def _task_title(task: Optional[str], task_owner: Optional[str]) -> Optional[str]:
    """``--task`` as the title to use, or ``None`` without it; the two flags are checked together."""
    if task is None:
        if task_owner:
            _fail(EXIT_INVALID_ARG, "INVALID_ARG", "--task-owner needs --task")
        return None
    if not task.strip():
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", "--task needs a title")
    return task.strip()


def _task_owner(people: list[dict], task_owner: Optional[str], flag: str = "--task") -> dict:
    """The one person the task goes to: the only person there, else the one ``--task-owner`` names.
    A person is known by their hub user id or their email — a conversation's members often carry no email."""
    from flow_sdk.cli.commands.contacts_cmd import match  # noqa: PLC0415

    owners = [p for p in people if p.get("user_id") or p.get("email")]
    if task_owner:
        owners = match(owners, task_owner)
    if len(owners) == 1:
        return owners[0]
    if not owners:
        who = f"{task_owner!r} is not" if task_owner else "nobody else is"
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", f"{flag} needs a person to own it: {who} in this conversation")
    names = ", ".join(f"{p.get('name') or ''} <{p.get('email') or p['user_id']}>".strip() for p in owners)
    _fail(EXIT_INVALID_ARG, "AMBIGUOUS", f"{flag} needs one owner; name one of: {names}")


def _open_task(port: int, title: str, description: str, owner: dict, conversation_id: str) -> str:
    """Create the task in ``conversation_id`` and hand it to ``owner``; its id. The app's "Create task" calls,
    in its order: the task under the working directory's project (a taken title becomes "title (2)"), then
    ``assign-task``. The task names its conversation from its first write, as "Task it" does: one linked
    only after the send is listed by the Tasks channel in between, and gets a second thread there."""
    from flow_sdk.cli.commands._common import project_for_path  # noqa: PLC0415
    from flow_sdk.fs_store.path_utils import is_valid_project_folder  # noqa: PLC0415

    cwd = os.getcwd()
    project_id = project_for_path(port, cwd, create=False) if is_valid_project_folder(cwd) else None
    url = _graph_url(port, f"project/{project_id}/task" if project_id else "task")
    for n in range(1, _TASK_TITLE_TRIES + 1):
        body = {"type": "task", "title": title if n == 1 else f"{title} ({n})", "description": description,
                "shared_context_entities": [f"conversation-{conversation_id}"]}
        try:
            resp = _local_post(url, json=body, timeout=30)
        except requests.exceptions.RequestException as e:
            _fail(EXIT_CONNECTION_ERROR, "CONNECTION_ERROR", f"Cannot reach Flowpad server at {url}: {e}")
        if resp.status_code != 409:
            break
    task_id = str(_envelope(resp).get("id") or "")
    if not task_id:
        _fail(EXIT_ACTION_FAILED, "ACTION_FAILED", "the task was not created")
    _post_json(
        _graph_url(port, f"task/{task_id}/assign-task"),
        {k: owner[k] for k in ("user_id", "email", "name") if owner.get(k)},
    )
    return task_id


def _task_chip(task_id: Optional[str]) -> dict:
    """The send-body fields that make a message carry the task (the app's ``Task.carriedBy``); none without one."""
    if not task_id:
        return {}
    ref = f"task-{task_id}"
    return {"asset_references": [ref], "shared_context_entities": ref}


def _link_task(port: int, task_id: Optional[str], conversation_id: str, sent: dict) -> None:
    """Make ``conversation_id`` the task's conversation and name the task in the answer ``sent``."""
    if not task_id:
        return
    _post_json(_graph_url(port, f"task/{task_id}/link-conversation"), {"conversation_id": conversation_id})
    sent["task_id"] = task_id


@conversation_app.command("ask-for-help")
def ask_for_help(
    message: Annotated[str, typer.Argument(help="What the machine needs help with.")],
    on_reply: Annotated[Optional[str], typer.Option("--on-reply", help=_ON_REPLY_HELP)] = None,
) -> None:
    """Open a ticket at this machine's configured help desk."""
    from flow_sdk.cli.app_config import graph_principal  # noqa: PLC0415

    graph = graph_principal()
    desk = ((graph or {}).get("support") or {}).get("desk_id")
    if not desk:
        _fail(EXIT_ACTION_FAILED, "NOT_CONFIGURED", "This machine has no configured help desk.")
    body = {
        "text": message,
        "recipients": [{"kind": "desk", "desk_project_id": desk}],
        "diagnose": False,
        **_origin_session(),
        **_on_reply_fields(on_reply, None),
    }
    _ok(_post_json(_graph_url(_discover_port(), "ask-for-help"), body))


@conversation_app.command(
    "send",
    help=(
        "Add a message to a conversation: text, and optionally files (--file, repeatable), "
        "a runnable prompt (--prompt), or a form (--form)."
    ),
)
def send_message(
    conversation_id: Annotated[str, typer.Argument(help=_CONV_ID_HELP)],
    message: Annotated[str, typer.Argument(help="Message text to send.")],
    reply_to: Annotated[
        Optional[str],
        typer.Option(
            "--reply-to",
            help="Message id to quote (stays in its thread if already in one; does not open a new thread).",
        ),
    ] = None,
    thread: Annotated[
        Optional[str],
        typer.Option(
            "--thread",
            help="Message id to open or join a thread on (sets thread_root_id).",
        ),
    ] = None,
    prompt: Annotated[
        Optional[str],
        typer.Option(
            "--prompt",
            help=(
                "A runnable prompt for the recipient. It rides inline on the message — "
                "never saved to the prompt library or the project."
            ),
        ),
    ] = None,
    session: Annotated[
        Optional[str],
        typer.Option(
            "--session",
            help=(
                "Live-session id (remote_worker_session) to send into. Needs something to run: "
                "--prompt, --command or --script."
            ),
        ),
    ] = None,
    command: Annotated[
        Optional[str],
        typer.Option(
            "--command",
            help=(
                "A shell command the host's machine runs in the session's folder; its exit code and output "
                "come back as the answer. No LLM on their side. Needs --session, and the host's approval of commands."
            ),
        ),
    ] = None,
    script: Annotated[
        Optional[str],
        typer.Option(
            "--script",
            help=(
                "A JavaScript body (or @file) run in the host's open Flowpad tab with `sdk` in scope; what it "
                "returns comes back as the answer. No LLM on their side. Needs --session, and the host's approval "
                "of Flowpad control."
            ),
        ),
    ] = None,
    form: Annotated[Optional[str], typer.Option("--form", help=_FORM_HELP)] = None,
    file: Annotated[
        Optional[list[str]],
        typer.Option("--file", help="A file to attach and upload; repeat for several (e.g. a git bundle, a report)."),
    ] = None,
    on_reply: Annotated[Optional[str], typer.Option("--on-reply", help=_ON_REPLY_HELP)] = None,
    wait: Annotated[
        Optional[str], typer.Option("--wait", help="How long to wait for the reply: 30m, 2h, 3d (default 3d).")
    ] = None,
    follow: Annotated[bool, typer.Option("--follow", help=_FOLLOW_HELP)] = False,
    private: Annotated[
        bool,
        typer.Option(
            "--private", help="Show it in the conversation to the user only; they share it with everyone or dismiss it."
        ),
    ] = False,
    task: Annotated[Optional[str], typer.Option("--task", help=_TASK_HELP)] = None,
    task_owner: Annotated[Optional[str], typer.Option("--task-owner", help=_TASK_OWNER_HELP)] = None,
    task_id: Annotated[Optional[str], typer.Option("--task-id", help=_TASK_ID_HELP)] = None,
    outcome: Annotated[Optional[str], typer.Option("--outcome", help=_OUTCOME_HELP)] = None,
    hand_to: Annotated[Optional[str], typer.Option("--hand-to", help=_HAND_TO_HELP)] = None,
    force: Annotated[bool, typer.Option("--force", help=_OUTSIDE_TICKET_HELP)] = False,
) -> None:
    cid = _conversation_id(conversation_id)
    if not (message or "").strip():
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", "message is required")
    task_title = _task_title(task, task_owner)
    if (outcome or hand_to) and not task_id:
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", "--outcome and --hand-to need --task-id: the task is never picked for you")
    if task_id and (task_title or private):
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", "--task-id does not go with --task or --private")
    if task_title and private:
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", "--task cannot ride a --private message: nobody would receive it")
    if task_title and not _signed_in():
        _fail(EXIT_ACTION_FAILED, "AUTH_REQUIRED", _SIGN_IN_FIRST)
    port = _discover_port()
    if not private:
        _refuse_outside_ticket(port, cid, force)
        _refuse_local_only(port, cid)
    body: dict = {"text": message, **_origin_session()}
    if task_id:
        # The backend checks it whole before anything is written, and answers the task as it is afterwards.
        body.update({"task_id": task_id.strip(), "outcome": (outcome or "").strip()})
        if hand_to:
            owner = _task_owner_in(port, cid, hand_to, "--hand-to")
            body["hand_to"] = {k: owner[k] for k in ("user_id", "email", "name") if owner.get(k)}
    if private:
        body["private"] = True
    if reply_to:
        body["reply_to_id"] = _message_id(reply_to)
    if thread:
        body["thread_root_id"] = _message_id(thread)
    if script and script.startswith("@"):
        try:
            script = Path(script[1:]).expanduser().read_text()
        except OSError as exc:
            _fail(EXIT_INVALID_ARG, "INVALID_ARG", f"--script file could not be read: {exc}")
    runs = {"prompt": prompt, "command": command, "control": script}
    given = [kind for kind, text in runs.items() if text and text.strip()]
    if len(given) > 1:
        _fail(
            EXIT_INVALID_ARG,
            "INVALID_ARG",
            "one turn runs one thing: give --prompt, --command or --script, not several",
        )
    if given:
        # The text to run travels as the turn's prompt text; the kind says what the host does with it.
        body["prompt_text"] = runs[given[0]]
        if given[0] != "prompt":
            if not session:
                _fail(
                    EXIT_INVALID_ARG,
                    "INVALID_ARG",
                    f"--{'script' if given[0] == 'control' else given[0]} needs --session",
                )
            body["turn_kind"] = given[0]
    if session:
        # With nothing to run the host's machine gets a chat line and runs nothing.
        if not given:
            _fail(
                EXIT_INVALID_ARG,
                "INVALID_ARG",
                "--session needs --prompt, --command or --script: the text alone is not run",
            )
        body["remote_worker_session_id"] = session.strip()
    if form:
        body["attachment"] = [_form_attachment(form)]
    body.update(_on_reply_fields(on_reply, wait))
    if follow:
        if not on_reply:
            _fail(EXIT_INVALID_ARG, "INVALID_ARG", "--follow needs --on-reply")
        body["follow"] = True
    attached = _read_files(file or [])
    # Last before the send: everything above can still refuse, and a refused send must leave no task.
    task_id = _open_task(port, task_title, message, _task_owner_in(port, cid, task_owner), cid) if task_title else None
    body.update(_task_chip(task_id))
    data = _post_json(
        _add_message_url(port, cid),
        body,
        not_found_hint=f"Conversation not found: {cid}",
        files=attached,
    )
    _link_task(port, task_id, cid, data)
    _emit_send_result(cid, data)


def _me(port: int) -> Optional[str]:
    """The signed-in hub user's id, so you are not your own contact."""
    from flow_sdk.cli.commands._common import get_graph_json  # noqa: PLC0415

    url = f"http://127.0.0.1:{port}/api/v1/cloud/status"
    data = get_graph_json(url, on_error=lambda *_: None) or {}  # type: ignore[arg-type,return-value]
    return ((data.get("user") or {}).get("id")) or None


def _conversation_row(port: int, conversation_id: str, *, refusal_is_none: bool = False) -> dict:
    """The conversation, or the command ends. With ``refusal_is_none`` a refused read is an empty row."""
    from flow_sdk.cli.commands._common import get_graph_json  # noqa: PLC0415

    def refuse(status: int, body: dict) -> None:
        if refusal_is_none:
            raise LookupError(conversation_id)
        if status == 404:
            _fail(EXIT_NOT_FOUND, "NOT_FOUND", f"Conversation not found: {conversation_id}")
        _fail(EXIT_ACTION_FAILED, "ACTION_FAILED", str(body.get("message") or f"HTTP {status}"))

    try:
        return get_graph_json(_graph_url(port, f"conversation/{conversation_id}"), on_error=refuse) or {}
    except LookupError:
        return {}


def _refuse_local_only(port: int, conversation_id: str) -> None:
    """Refuse a send into a Flowpad conversation that is only on this computer: nobody would ever receive it."""
    conversation = _conversation_row(port, conversation_id)
    transport = (conversation.get("channel_spec") or {}).get("transport")
    if transport != ChannelTransport.FLOWPAD or conversation.get("remote") or conversation.get("awaits_hub"):
        return
    _fail(
        EXIT_ACTION_FAILED,
        "LOCAL_ONLY",
        f"conversation {conversation_id} is only on this computer, so nothing was sent: nobody else would get it. "
        "Start one with the people it is for: `flow conversation new <who> <message>`.",
    )


_OUTSIDE_TICKET_HELP = (
    "Write outside the ticket this session was started from -- only when the user asked for that conversation."
)


def _refuse_outside_ticket(port: int, conversation_id: str, force: bool) -> None:
    """A session started from a help-desk ticket acts in that ticket: its customer side, or its team side. Anywhere
    else the customer gets a second conversation about the same problem."""
    ticket = "" if force else _attached_conversation(port)
    if not ticket or ticket == conversation_id:
        return
    from flow_sdk.builtin.conversation import ConversationKind  # noqa: PLC0415

    if _conversation_row(port, ticket).get("kind") != ConversationKind.HELPDESK:
        return
    # Its team side only words the refusal: not being able to read it must not replace why nothing was sent.
    team = _conversation_row(port, f"{ticket}/team_conversation", refusal_is_none=True).get("id")
    if team == conversation_id:
        return
    # `team` says its text only when it opens the team side; an open one is written to like any conversation.
    to_team = f"send {team}" if team else f"team {ticket}"
    _fail(
        EXIT_ACTION_FAILED,
        "ATTACHED",
        f"not sent: this session works in ticket {ticket}, so everything goes through it",
        {
            "conversation_id": ticket,
            "remediation": [
                f'to the customer: flow conversation send {ticket} "<text>"',
                f"a live session with the customer: flow conversation live-session {ticket}",
                f'to the team only: flow conversation {to_team} "<text>"',
                "only when the user asked for that other conversation: add --force",
            ],
        },
    )


def _task_owner_in(port: int, conversation_id: str, task_owner: Optional[str], flag: str = "--task") -> dict:
    """Who ``send --task`` / ``--hand-to`` gives the task to: a person in the conversation other than you."""
    conversation = _conversation_row(port, conversation_id)
    me = _me(port)
    return _task_owner(
        [m for m in conversation.get("members") or [] if not (me and m.get("user_id") == me)], task_owner, flag
    )


def _signed_in() -> bool:
    """Whether a hub request from this instance carries credentials (the UI's cloud-login gate)."""
    from flow_sdk.cli.auth import hub_login  # noqa: PLC0415

    return hub_login.hub_auth_available()


@conversation_app.command(
    "live-session",
    help=(
        "Start a live session on the other person's machine (they approve it), or show the one already "
        "open. Answers the session id, its status and `turn_kinds` (what the host approved: prompt, "
        "command, control). Once it is past `pending`, send a turn with "
        '`flow conversation send <id> "<what they read>" --session <session id>` and one of '
        '`--prompt "<text>"`, `--command "<shell>"`, `--script "<js>"`. Run it again to re-check the status, '
        "or pass --on-reply to be woken when they approve or decline. --status reads it without asking for one; "
        "--end ends the open one."
    ),
)
def start_live_session(
    conversation_id: Annotated[str, typer.Argument(help=_CONV_ID_HELP)],
    reply_policy: Annotated[
        Optional[ReplyPolicy],
        typer.Option(
            "--reply-policy",
            help="auto (default): their replies come back as soon as captured; review: kept as their draft first.",
        ),
    ] = None,
    kinds: Annotated[
        Optional[str],
        typer.Option(
            "--kinds",
            help="What to ask the host to allow, comma separated: prompt,command,control (default: all three).",
        ),
    ] = None,
    on_reply: Annotated[
        Optional[str],
        typer.Option("--on-reply", help="Wake this session with this prompt when they approve or decline."),
    ] = None,
    status: Annotated[
        bool,
        typer.Option("--status", help="Only read your newest session here (any state, or `none`); asks for nothing."),
    ] = False,
    end: Annotated[
        bool, typer.Option("--end", help="End your open session here: their machine closes to you.")
    ] = False,
    force: Annotated[bool, typer.Option("--force", help=_OUTSIDE_TICKET_HELP)] = False,
) -> None:
    cid = _conversation_id(conversation_id)
    if status or end:
        if status and end:
            _fail(EXIT_INVALID_ARG, "INVALID_ARG", "--status reads, --end ends: pass one")
        if reply_policy or kinds or on_reply:
            _fail(EXIT_INVALID_ARG, "INVALID_ARG", "--reply-policy, --kinds and --on-reply only go with a request")
        _session_read_or_end(cid, end)
        return
    # Signed out, the request is saved here as pending and never reaches the host, while the
    # action still answers success -- refuse up front, as the UI's login gate does.
    if not _signed_in():
        _fail(EXIT_ACTION_FAILED, "AUTH_REQUIRED", _SIGN_IN_FIRST)
    port = _discover_port()
    _refuse_outside_ticket(port, cid, force)
    data = _post_json(
        _graph_url(port, f"conversation/{cid}/live-session"),
        {
            **({"reply_policy": reply_policy.value} if reply_policy else {}),
            **({"turn_kinds": [k.strip() for k in kinds.split(",") if k.strip()]} if kinds else {}),
            **({**_origin_session(), **_on_reply_fields(on_reply, None)} if on_reply else {}),
        },
        not_found_hint=f"Conversation not found: {cid}",
    )
    _ok({"conversation_id": cid, "session_id": data.get("id"), **{k: data.get(k) for k in _SESSION_FIELDS}})


_SESSION_FIELDS = (
    "status",
    "host_user_id",
    "host_name",
    "reply_policy",
    "requested_turn_kinds",
    "turn_kinds",
    "host_version",
)


def _session_read_or_end(cid: str, end: bool) -> None:
    """``--status`` / ``--end``: your newest live session in this conversation, read or ended -- never a request."""
    port = _discover_port()
    data = _post_json(
        _graph_url(port, f"conversation/{cid}/live-session"),
        {"status_only": True},
        not_found_hint=f"Conversation not found: {cid}",
    )
    sid = data.get("id")
    if end:
        if not sid or data.get("status") in ("ended", "declined", "none"):
            _fail(EXIT_NOT_FOUND, "NOT_FOUND", f"no open live session in conversation {cid}")
        data = _post_json(_graph_url(port, f"remote_worker_session/{sid}/disconnect"), {})
    _ok({"conversation_id": cid, "session_id": sid, **{k: data.get(k) for k in _SESSION_FIELDS}})


def _resolve_contact(contacts: list, who: str) -> dict:
    """``who`` (an email, a hub user id or a name) as one participant
    ``{name, email, user_id}`` — through the address book, so a name works.
    An email nobody knows yet is still a valid recipient (the hub invites them)."""
    from flow_sdk.api.api_types.identifier import is_valid_entity_id  # noqa: PLC0415
    from flow_sdk.builtin.user import normalize_email  # noqa: PLC0415
    from flow_sdk.cli.commands.contacts_cmd import match  # noqa: PLC0415

    found = match(contacts, who)
    if len(found) == 1:
        c = found[0]
        return {"name": c.get("name"), "email": c.get("email"), "user_id": c.get("user_id")}
    if "@" in who and not found:
        return {"name": None, "email": normalize_email(who), "user_id": None}
    if not found and is_valid_entity_id(who.strip()):
        return {"name": None, "email": None, "user_id": who.strip()}  # a hub user id is a person, known or not
    if not found:
        _fail(EXIT_NOT_FOUND, "NOT_FOUND", f"No contact matches {who!r}. Ask for their email.")
    names = ", ".join(f"{c.get('name')} <{c.get('email') or c.get('user_id')}>" for c in found)
    _fail(EXIT_INVALID_ARG, "AMBIGUOUS", f"{who!r} matches {len(found)} contacts: {names}. Pass the email.")


def split_people(who: str) -> list[str]:
    """``who`` as the people it names: separated by ``,`` or ``;`` (the mail-client habit), trimmed,
    blanks and repeated spellings dropped, in order."""
    return list(dict.fromkeys(part.strip() for part in re.split(r"[,;]", who or "") if part.strip()))


def _handle(person: dict) -> str:
    """How the hub is told who a person is: their email, else their hub user id."""
    return person["email"] or person["user_id"]


@conversation_app.command(
    "new",
    help=(
        "Start a conversation with one or more people and send the first message. <who> is an email, "
        "a hub user id, or a name from `flow contacts find` -- several separated by `,` or `;` "
        "(`gadi@langware.ai,Tzahi Mazuz`) start ONE group conversation with all of them."
    ),
)
def new_conversation(
    who: Annotated[str, typer.Argument(help="Email, hub user id, or contact name; separate several with , or ;.")],
    message: Annotated[str, typer.Argument(help="First message text.")],
    title: Annotated[Optional[str], typer.Option("--title", help="Conversation title.")] = None,
    parent: Annotated[
        Optional[str], typer.Option("--parent", help="Group under this conversation in your Stream Inbox.")
    ] = None,
    form: Annotated[Optional[str], typer.Option("--form", help=_FORM_HELP)] = None,
    on_reply: Annotated[Optional[str], typer.Option("--on-reply", help=_ON_REPLY_HELP)] = None,
    wait: Annotated[
        Optional[str], typer.Option("--wait", help="How long to wait for the reply: 30m, 2h, 3d (default 3d).")
    ] = None,
    task: Annotated[Optional[str], typer.Option("--task", help=_TASK_HELP)] = None,
    task_owner: Annotated[Optional[str], typer.Option("--task-owner", help=_TASK_OWNER_HELP)] = None,
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help="Start it although this session works in another conversation -- only when the user asked for a "
            "new one.",
        ),
    ] = False,
) -> None:
    if not (message or "").strip():
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", "message is required")
    task_title = _task_title(task, task_owner)
    form_att = _form_attachment(form) if form else None
    reply_fields = _on_reply_fields(on_reply, wait)
    wanted = split_people(who)
    if not wanted:
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", "name at least one person to talk to")
    port = _discover_port()
    # A session started from a conversation answers there: a failure in it is reported, never routed around
    # through a second conversation with the same people.
    attached = "" if force else _attached_conversation(port)
    if attached:
        _fail(
            EXIT_ACTION_FAILED,
            "ATTACHED",
            f"not sent: this session works in conversation {attached}, so a message goes there",
            {
                "conversation_id": attached,
                "remediation": [
                    f'flow conversation send {attached} "<text>"',
                    "a failure there is reported to the user as it is, not routed around",
                    "only when the user asked for a new conversation: add --force",
                ],
            },
        )
    # The local sign-in check, not `conversation-list`: that route answers the same flag but runs a full
    # hub sync first (seconds), only for the result to be thrown away.
    if not _signed_in():
        _fail(EXIT_ACTION_FAILED, "AUTH_REQUIRED", _SIGN_IN_FIRST)
    from flow_sdk.cli.commands.contacts_cmd import load_contacts  # noqa: PLC0415

    # Resolved before anything is written: one unknown or ambiguous name stops the whole call. Two
    # spellings of one person ("Gadi", "gadi@...") collapse to one member.
    contacts = [c for c in load_contacts(port) if c["kind"] == "person"]  # a Flowpad conversation is with people
    people = list({_handle(p): p for p in (_resolve_contact(contacts, w) for w in wanted)}.values())
    invitees = [_handle(p) for p in people]
    # Picked before anything is written: an unclear owner stops the whole call.
    owner = _task_owner(people, task_owner) if task_title else None

    default_title = ", ".join(p.get("name") or _handle(p) for p in people)
    payload = {"title": title or default_title, "members": people}
    if parent is not None:
        payload["parent_conversation_id"] = _conversation_id(parent)
    created = _post_json(_graph_url(port, "conversation"), payload)
    cid = str(created.get("id") or "")
    if not cid:
        _fail(EXIT_ACTION_FAILED, "ACTION_FAILED", "conversation was not created")
    retry = f"conversation {cid} was created but nothing was sent; fix that and run `flow conversation new` again"
    shown = ", ".join(invitees)
    try:
        resp = _local_post(_graph_url(port, f"conversation/{cid}/share"), json={"recipients": invitees}, timeout=30)
        body = resp.json()
    except (requests.exceptions.RequestException, ValueError) as e:
        _fail(EXIT_ACTION_FAILED, "SHARE_FAILED", f"inviting {shown} failed ({e}); {retry}")
    if resp.status_code != 200 or body.get("status") != "SUCCESS":
        _fail(
            EXIT_ACTION_FAILED,
            "SHARE_FAILED",
            f"inviting {shown} failed ({body.get('message') or resp.status_code}); {retry}",
        )
    first: dict = {"text": message, **_origin_session()}
    if form_att:
        first["attachment"] = [form_att]
    first.update(reply_fields)
    # The task goes to its owner before the opening message, which carries it.
    task_id = _open_task(port, task_title, message, owner, cid) if owner else None
    first.update(_task_chip(task_id))
    data = _post_json(_add_message_url(port, cid), first)
    data["invited"] = invitees
    _link_task(port, task_id, cid, data)
    _emit_send_result(cid, data)


@conversation_app.command(
    "team",
    help=(
        "Open the private team conversation of a help-desk ticket you work, with your first message. "
        "The desk makes it and puts its staff in it; one per ticket, so a second call returns the same "
        "conversation. Use this instead of `new` for a ticket: a deployed agent may not create a "
        "conversation or choose who is in it."
    ),
)
def team_conversation(
    ticket_id: Annotated[str, typer.Argument(help="The help-desk ticket (conversation) id.")],
    message: Annotated[str, typer.Argument(help="First message text, for the team.")],
    title: Annotated[
        Optional[str], typer.Option("--title", help="Short title; the desk prefixes the ticket id.")
    ] = None,
) -> None:
    cid = _conversation_id(ticket_id)
    if not (message or "").strip():
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", "message is required")
    port = _discover_port()
    if _is_deployed_agent_process(port):
        _fail(
            EXIT_INVALID_ARG,
            "USE_GUEST_MESSAGE",
            "A deployed agent writes to a ticket's team side only as a guest message, which the hub screens first: "
            f'flow conversation guest {cid} "<text>"',
        )
    if not _signed_in():
        _fail(EXIT_ACTION_FAILED, "AUTH_REQUIRED", _SIGN_IN_FIRST)
    data = _post_json(
        _graph_url(port, f"conversation/{cid}/open_team_conversation"),
        {"title": title or "", "text": message},
        timeout=60,
    )
    _ok({"conversation_id": data.get("id"), "title": data.get("title"), "ticket_id": cid})


def _calling_process(port: int) -> dict:
    """The session this command runs in, as the app stores it; ``{}`` in a plain shell or when it cannot be read."""
    pid = _current_process_id()
    if not pid:
        return {}
    try:
        resp = _local_get(_graph_url(port, f"agentic_process/{pid}"), timeout=15)
        data = resp.json().get("data") if resp.status_code == 200 else None
    except (requests.exceptions.RequestException, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _is_deployed_agent_process(port: int) -> bool:
    """Whether this command runs inside a process a DEPLOYMENT started (an agent serving a channel), as opposed to a
    person's own session or a plain shell. A process the lookup cannot read counts as a person's: the hub's role
    check is the enforcement, this only points the agent to the right command."""
    return bool(_calling_process(port).get("deployment_id"))


def _attached_conversation(port: int) -> str:
    """The conversation this session was started from (a ticket, a help request, a message), else ``""``."""
    target = str(_calling_process(port).get("target_typeid_str") or "")
    return target.split("conversation-", 1)[1] if target.startswith("conversation-") else ""


@conversation_app.command(
    "guest",
    help=(
        "Post a guest message to a help-desk ticket's team side: the support agent's only way to write there. The hub "
        "screens it before anyone on the team can read it, and answers its status (pending / passed / held)."
    ),
)
def guest_message(
    ticket_id: Annotated[str, typer.Argument(help="The help-desk ticket (conversation) id.")],
    message: Annotated[str, typer.Argument(help="The message text, for the team.")],
) -> None:
    cid = _conversation_id(ticket_id)
    if not (message or "").strip():
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", "message is required")
    port = _discover_port()
    if not _signed_in():
        _fail(EXIT_ACTION_FAILED, "AUTH_REQUIRED", _SIGN_IN_FIRST)
    data = _post_json(_graph_url(port, f"conversation/{cid}/guest_message"), {"text": message}, hub=True)
    # The hub answers the queue item: its id, the reference message in the team conversation, and its status.
    _ok({"ticket_id": cid, **{k: data.get(k) for k in ("id", "reference_id", "status")}})


@conversation_app.command(
    "close",
    help=(
        "End a conversation the way its channel does: a call is hung up, a help-desk ticket closed (the customer "
        "confirmed they got what they wanted), a chat marked ended until somebody writes again."
    ),
)
def close_conversation(
    conversation_id: Annotated[str, typer.Argument(help=_CONV_ID_HELP)],
    text: Annotated[str, typer.Argument(help="Last words, said first. On a call, spoken before the line closes.")] = "",
) -> None:
    cid = _conversation_id(conversation_id)
    data = _post_json(_graph_url(_discover_port(), f"conversation/{cid}/close"), {"text": text})
    _ok({"conversation_id": cid, **data})


@conversation_app.command(
    "solved",
    help=(
        "Say a help-desk ticket looks solved when the customer has not confirmed it. The hub closes it by itself after "
        "the desk's number of days, unless somebody writes in it first."
    ),
)
def mark_ticket_solved(
    ticket_id: Annotated[str, typer.Argument(help="The help-desk ticket (conversation) id.")],
) -> None:
    """The answer carries the status of the row the hub returned: what the ticket is now, not what was asked for."""
    from flow_sdk.builtin.conversation import ConversationKind  # noqa: PLC0415

    cid = _conversation_id(ticket_id)
    port = _discover_port()
    if _conversation_row(port, cid).get("kind") != ConversationKind.HELPDESK:
        # A chat's task is not a ticket: the hub would settle the chat and leave the task open (2026-12-21).
        _fail(
            EXIT_ACTION_FAILED,
            "NOT_A_TICKET",
            f"nothing changed: conversation {cid} is not a help-desk ticket. A task in it is closed by its id: "
            "`flow task status done <task id>`.",
        )
    if not _signed_in():
        _fail(EXIT_ACTION_FAILED, "AUTH_REQUIRED", _SIGN_IN_FIRST)
    row = _post_json(_graph_url(port, f"conversation/{cid}/mark_solved"), {}, hub=True)
    _ok({"ticket_id": cid, "verdict": "solved", "status": (row or {}).get("status")})


#: Entity types that live on the hub only: no desktop holds a row for them, so asking this
#: machine whether one exists answers "unknown entity type" (422), never "found".
_HUB_ONLY_ATTACHABLE = frozenset({"git_repo"})


def _entity_typeid_or_none(target: str):
    """Return the parsed ``TypeId`` if ``target`` is a ``<type>-<uuid>`` entity
    reference (UUID id specifically), else ``None``.

    Restricting the id to a real UUID keeps filenames that merely contain a
    dash (``FLOWPAD-1431.md``, ``my-notes.txt``) out of the entity branch — a
    file path is the fallback for anything that isn't a clean TypeId.
    """
    from flow_sdk.api.api_types.identifier import is_valid_uuid  # noqa: PLC0415
    from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415

    try:
        tid = TypeId(target)
    except Exception:  # noqa: BLE001
        return None
    return tid if (tid.type and tid.id and is_valid_uuid(tid.id)) else None


@conversation_app.command(
    "attach",
    help=(
        "Add a message with an attachment. <target> is auto-detected: a "
        "'<type>-<uuid>' TypeId attaches that entity (must exist); anything "
        "else is treated as a file path (must exist) and uploaded."
    ),
)
def attach_message(
    conversation_id: Annotated[str, typer.Argument(help=_CONV_ID_HELP)],
    target: Annotated[
        str,
        typer.Argument(help="A '<type>-<uuid>' entity TypeId OR a path to a file."),
    ],
    message: Annotated[str, typer.Argument(help="Message text to send with the attachment.")],
    session: Annotated[
        Optional[str],
        typer.Option(
            "--session",
            help=(
                "Live-session id (remote_worker_session). Stamps the message "
                "into that session's exchange — it groups into the live-session "
                "view and the receiver eager-pulls the body bundle, so attached "
                "files are clickable on arrival."
            ),
        ),
    ] = None,
    force: Annotated[bool, typer.Option("--force", help=_OUTSIDE_TICKET_HELP)] = False,
) -> None:
    cid = _conversation_id(conversation_id)
    tgt = (target or "").strip()
    if not tgt:
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", "target (entity TypeId or file path) is required")
    if not (message or "").strip():
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", "message is required")

    port = _discover_port()
    _refuse_outside_ticket(port, cid, force)
    _refuse_local_only(port, cid)
    url = _add_message_url(port, cid)

    tid = _entity_typeid_or_none(tgt)
    if tid is not None:
        if tid.type not in _HUB_ONLY_ATTACHABLE:
            # Entity reference — validate it exists before referencing it.
            probe_url = _graph_url(port, f"{tid.type}/{tid.id}")
            try:
                probe = _local_get(probe_url, timeout=15)
            except requests.exceptions.RequestException as e:
                _fail(EXIT_CONNECTION_ERROR, "CONNECTION_ERROR", f"Cannot reach Flowpad server at {probe_url}: {e}")
                return
            if probe.status_code == 404:
                _fail(EXIT_NOT_FOUND, "NOT_FOUND", f"Entity not found: {tgt}")
            if probe.status_code != 200:
                _fail(EXIT_ACTION_FAILED, "ACTION_FAILED", f"Could not resolve entity {tgt}: HTTP {probe.status_code}")
        entity_body = {"text": message, "asset_references": [tgt], **_origin_session()}
        if session:
            entity_body["remote_worker_session_id"] = session.strip()
        data = _post_json(
            url,
            entity_body,
            not_found_hint=f"Conversation not found: {cid}",
        )
        _emit_send_result(cid, data)
        return

    # File path — validate on disk, then multipart-upload under the "files" field.
    if not os.path.isfile(os.path.expanduser(tgt)):
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", f"Not a TypeId and not an existing file: {tgt}")
    form_fields = {"text": message, **_origin_session()}
    if session:
        form_fields["remote_worker_session_id"] = session.strip()
    data = _post_json(url, form_fields, files=_read_files([tgt]), not_found_hint=f"Conversation not found: {cid}")
    _emit_send_result(cid, data)


class AssetVerb(StrEnum):
    LIST = "list"
    NEED = "need"
    REQUEST = "request"
    SHARE = "share"
    INSTALL = "install"
    REMOVE = "remove"


@conversation_app.command(
    "asset",
    help=(
        "Give and get assets (a skill, an agent, an app, a channel …) in a Flowpad conversation. "
        "list: what it needs and what of it is here. need: say it needs one. request: ask everyone for one — it "
        "installs by itself once shared. share: give one, with what it needs. install / remove: here."
    ),
)
def conversation_asset(
    verb: Annotated[AssetVerb, typer.Argument(help="list, need, request, share, install or remove.")],
    conversation_id: Annotated[str, typer.Argument(help=_CONV_ID_HELP)],
    asset: Annotated[str, typer.Argument(help="'<type>-<uuid>': yours, or one `list` names.")] = "",
    text: Annotated[str, typer.Option("--text", help="need, request, share: say it in your own words.")] = "",
    include_gitignored: Annotated[
        bool, typer.Option("--include-gitignored", help="share: send the files git excludes too.")
    ] = False,
) -> None:
    from flow_sdk.cli.commands._common import get_graph_json, post_graph_json  # noqa: PLC0415

    def _refused(status_code: int, body: dict) -> NoReturn:
        _fail(EXIT_ACTION_FAILED, "REFUSED", str(body.get("message") or f"HTTP {status_code}"))

    cid = _conversation_id(conversation_id)
    if verb is AssetVerb.LIST:
        url = _graph_url(_discover_port(), f"conversation/{cid}/assets")
        _ok({"conversation_id": cid, "assets": get_graph_json(url, params={"wait": "true"}, timeout=60, on_error=_refused)})
        return
    if _entity_typeid_or_none(asset) is None:
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", "an asset '<type>-<uuid>' is required")
    answer = post_graph_json(
        _graph_url(_discover_port(), f"conversation/{cid}/asset-exchange"),
        {"verb": verb.value, "asset": asset.strip(), "text": text, "include_gitignored": include_gitignored},
        timeout=300,  # an install downloads
        on_error=_refused,
    )
    _ok({"conversation_id": cid, **answer})


@conversation_app.command(
    "reply",
    help="Say something to the person in a conversation, on the channel they use (WhatsApp, email, voice …).",
)
def reply_on_channel(
    conversation_id: Annotated[str, typer.Argument(help=_CONV_ID_HELP)],
    text: Annotated[str, typer.Argument(help="What to say (may be empty when sending files).")] = "",
    reply_to: Annotated[
        Optional[str],
        typer.Option("--reply-to", help="Message id to quote (on email/Slack: to answer in its thread)."),
    ] = None,
    file: Annotated[
        Optional[list[str]],
        typer.Option("--file", help="A file to send; repeat for several. The channel refuses what it cannot take."),
    ] = None,
    wait: Annotated[
        bool,
        typer.Option("--wait", help="Wait until the channel answered: says sent / drafted, or exits with its refusal."),
    ] = False,
) -> None:
    cid = _conversation_id(conversation_id)
    if not ((text or "").strip() or (file or [])):
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", "text (or --file) is required")
    data = post_channel_reply(cid, text, file or [], reply_to=reply_to, wait=wait)
    _ok({"conversation_id": cid, **data})


def post_channel_reply(
    conversation_id: str, text: str, file_paths: list[str], *, reply_to: Optional[str] = None, wait: bool = False
) -> dict:
    """Send TEXT (and any FILE_PATHS) out on a conversation's OWN channel, through the file-capable
    reply route (``outbound.send_to`` → ``outgoing_files``, quoting, the channel's capability check).
    Returns the reply's data envelope; exits via ``_fail`` on a missing file or a channel refusal.
    Shared by ``conversation reply`` and ``channels send`` so both reflect onto the one send path.
    ``wait`` holds the call until the channel answered: the data then carries ``status`` (sent /
    drafted), and a send that did not go out exits via ``_fail`` with the channel's own words."""
    from flow_sdk.cli.commands._common import local_request  # noqa: PLC0415

    cid = _conversation_id(conversation_id)
    paths = [os.path.abspath(os.path.expanduser(p)) for p in file_paths]
    missing = [p for p in paths if not os.path.isfile(p)]
    if missing:
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", f"no such file: {missing[0]}")
    payload = {
        "text": text,
        "files": paths,
        **({"reply_to_id": reply_to.strip()} if reply_to else {}),
        **({"wait": True} if wait else {}),
        **_origin_session(),
    }
    url = f"http://127.0.0.1:{_discover_port()}/api/v1/conversations/{cid}/reply"
    body = local_request("POST", url, json=payload, timeout=300 if wait else 30).json()
    if body.get("status") != "SUCCESS":
        _fail(7, "REFUSED", str(body.get("message") or body))
    return body.get("data") or {}


@conversation_app.command(
    "react",
    help="Put an emoji on a channel message (WhatsApp, Telegram, Slack …); --remove takes it back.",
)
def react_to_message(
    message_id: Annotated[str, typer.Argument(help=_MSG_ID_HELP)],
    emoji: Annotated[str, typer.Argument(help="The emoji, e.g. 👍 (empty with --remove: all of ours).")] = "",
    remove: Annotated[bool, typer.Option("--remove", help="Take the reaction back.")] = False,
) -> None:
    from flow_sdk.cli.commands._common import local_request  # noqa: PLC0415

    mid = _message_id(message_id)
    if not (emoji.strip() or remove):
        _fail(EXIT_INVALID_ARG, "INVALID_ARG", "an emoji is required")
    url = _graph_url(_discover_port(), f"flow_message/{mid}/react")
    body = local_request("POST", url, json={"emoji": emoji.strip(), "remove": remove}, timeout=30).json()
    if body.get("status") != "SUCCESS":
        _fail(7, "REFUSED", str(body.get("message") or body))
    _ok({"message_id": mid, **(body.get("data") or {})})
