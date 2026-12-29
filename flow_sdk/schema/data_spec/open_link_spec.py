"""The deep link an ``open`` resolver hands the desktop UI.

``GET <type>/<id>/open`` asks the type's ``resolve_open`` where the link goes;
the answer is one of these, and ``deep_link_redirect`` turns it into the
``/dock/home?action=open&…`` URL that ``IncomingDeepLink`` reads.
"""

from __future__ import annotations

from typing import Literal, Optional

from flow_sdk.schema.data_spec.spec import DataSpec


class OpenLinkSpec(DataSpec):
    """The fields every ``action=open`` deep link shares."""

    action: Literal["open"] = "open"
    #: Shown while the UI opens it (a dialog title, a loading line).
    title: Optional[str] = None
    #: Who sent it, for "X shared … with you".
    sender_name: Optional[str] = None
    #: A ``GitOrigin`` as JSON: the repo the UI clones or pulls before opening.
    git_origin: Optional[str] = None

    def to_query(self) -> dict[str, str]:
        """The URL params: unset and empty fields are left out."""
        return {k: v for k, v in self.model_dump(exclude_none=True).items() if v != ""}


class MessageOpenLinkSpec(OpenLinkSpec):
    """A message or notification: land in its conversation, or its task's flow."""

    #: The message id, kept for traceability and as the UI's fallback.
    fm: str
    conversation_id: Optional[str] = None
    task_id: Optional[str] = None


class ProjectOpenLinkSpec(OpenLinkSpec):
    """A shared project: set it up, open it, or say why it can't be opened."""

    project_id: str
    #: ``"1"`` — not on this desktop yet: run the "X shared a project" set-up.
    setup_git: Optional[Literal["1"]] = None
    #: The hub refused it (``unavailable``) or could not be reached (``unreachable``).
    project_error: Optional[Literal["unavailable", "unreachable"]] = None
    #: Its name is already this project's here: the set-up asks — open that one, or
    #: install this one under ``suggested_name`` (or a name the receiver types).
    existing_project_id: Optional[str] = None
    suggested_name: Optional[str] = None
    #: The asset of it the person was sent to (an agent's typeid): what opens instead of the project's home.
    opens: Optional[str] = None
