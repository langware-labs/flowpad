"""``flow contacts ...`` — the address book: people and rooms, the project's own first.

    flow contacts list                    — everyone and every room known here
    flow contacts find <text>             — those whose name, email, hub id or channel address contains <text>
    flow contacts attach|detach <channel> <address>   — a project's stakeholders (a room, or a trusted person)

Each entry says what it is (``kind``: ``person`` / ``room``), how it is reached (a person's ``profiles``,
a room's ``channel`` + ``address``) and what it is to the project (``project``: ``member`` /
``stakeholder``). The project is ``--project``, else the working directory's. The backend builds the list
(``GET graph/contacts``); this file only asks. Write to one with ``flow channels send <channel> --to
<address>``, or ``flow conversation new <email>`` on Flowpad.
"""

from __future__ import annotations

import os
from typing import NoReturn, Optional

import typer
from typing_extensions import Annotated

from flow_sdk.cli.commands._common import (
    discover_port,
    fail,
    get_graph_json,
    graph_url,
    ok,
    post_graph_json,
    project_for_path,
)

contacts_app = typer.Typer(
    name="contacts",
    help="The address book: find people and rooms (the project's own first), attach them to a project.",
    add_completion=False,
    no_args_is_help=True,
)

EXIT_NOT_FOUND = 4
EXIT_ACTION_FAILED = 7


def _on_error(status: int, body: dict) -> NoReturn:
    code = body.get("error_code") or (body.get("data") or {}).get("error_code")  # UNTRUSTED: trust the person first
    fail(EXIT_ACTION_FAILED, str(code or "ACTION_FAILED"),
         str(body.get("message") or f"HTTP {status}"))


def _me(port: int) -> Optional[str]:
    """The signed-in hub user's id, so you are not your own contact."""
    url = f"http://127.0.0.1:{port}/api/v1/cloud/status"
    data = get_graph_json(url, on_error=lambda *_: None) or {}  # type: ignore[arg-type,return-value]
    return ((data.get("user") or {}).get("id")) or None


def _project(port: int, project: str) -> Optional[str]:
    """The project to read the address book for: the one named, else the working directory's, else none."""
    if project:
        return project.removeprefix("project-")
    try:
        return project_for_path(port, os.getcwd(), create=False)
    except SystemExit:  # a folder that cannot be a project: the address book is still whole
        return None


def load_contacts(port: int, *, project: Optional[str] = None, text: str = "", people_only: bool = True) -> list[dict]:
    """The address book as the backend lists it; ``people_only`` drops the rooms (whom a Flowpad conversation is with)."""
    params = {k: v for k, v in (("project", project), ("text", text)) if v}
    found = (get_graph_json(graph_url(port, "contacts"), params=params, on_error=_on_error) or {}).get("contacts", [])
    return [c for c in found if c["kind"] == "person"] if people_only else found


def match(contacts: list[dict], text: str) -> list[dict]:
    """Contacts whose name, email or hub id contains ``text`` (case-insensitive);
    an exact email or hub id wins outright."""
    q = text.strip().lower()
    exact = [c for c in contacts if q in ((c.get("email") or ""), (c.get("user_id") or "").lower())]
    if exact:
        return exact
    return [c for c in contacts if any(q in (c.get(f) or "").lower() for f in ("name", "email", "user_id"))]


ProjectOpt = Annotated[str, typer.Option("--project", help="Project id; default: the working directory's project.")]


@contacts_app.command("list", help="List everyone and every room in the address book, the project's own first.")
def list_contacts(project: ProjectOpt = "") -> None:
    port = discover_port()
    contacts = load_contacts(port, project=_project(port, project), people_only=False)
    ok({"total": len(contacts), "contacts": contacts})


@contacts_app.command("find", help="Find people and rooms whose name, email, hub id or channel address contains <text>.")
def find_contacts(
    text: Annotated[str, typer.Argument(help="A name, an email, a hub id, a room name or a channel address (or part of it).")],
    project: ProjectOpt = "",
) -> None:
    port = discover_port()
    found = load_contacts(port, project=_project(port, project), text=text, people_only=False)
    if not found:
        fail(EXIT_NOT_FOUND, "NOT_FOUND", f"No contact or room matches {text!r}. Ask who is meant.")
    ok({"total": len(found), "contacts": found})


def _stakeholder(attached: bool, channel: str, address: str, room: bool, name: str, project: str) -> None:
    port = discover_port()
    project_id = _project(port, project)
    if not project_id:
        fail(EXIT_NOT_FOUND, "NO_PROJECT", f"{os.getcwd()} is not a project folder; pass --project or cd into one")
    body = {"kind": "room" if room else "person", "channel": channel, "address": address, "name": name}
    action = "stakeholders-attach" if attached else "stakeholders-detach"
    ok({"project": project_id, "stakeholders": post_graph_json(graph_url(port, f"project/{project_id}/{action}"), body, on_error=_on_error)})


RoomOpt = Annotated[bool, typer.Option("--room", help="The address is a room (a Slack channel, a group), not a person.")]


@contacts_app.command("attach", help="Attach a room, or a person you trust, to the project as a stakeholder.")
def attach(channel: str, address: str, room: RoomOpt = False, name: Annotated[str, typer.Option("--name")] = "",
           project: ProjectOpt = "") -> None:
    _stakeholder(True, channel, address, room, name, project)


@contacts_app.command("detach", help="Detach a room or a person from the project.")
def detach(channel: str, address: str, room: RoomOpt = False, project: ProjectOpt = "") -> None:
    _stakeholder(False, channel, address, room, "", project)
