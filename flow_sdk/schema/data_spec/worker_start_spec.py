"""``worker.start`` / ``worker.started`` — "start a worker on this", asked and answered (``start-worker``)."""

from __future__ import annotations

from typing import ClassVar, Literal, Optional

from flow_sdk.schema.data_spec.agent_spec import SessionStartSpec
from flow_sdk.schema.data_spec.spec import DataSpec


class ProjectChoiceSpec(DataSpec):
    """The person's answer to "which project?": one of theirs (kept for next time), or none, for this run only.
    Neither: the item's own project, and the question when it has none."""

    spec_kind: ClassVar[str] = "worker.project_choice"

    project_id: Optional[str] = None
    skip_project: bool = False

    @classmethod
    def of(cls, body: dict) -> "ProjectChoiceSpec":
        """The choice in a request that says more than that (approve, run)."""
        return cls(project_id=str(body.get("project_id") or "").strip(), skip_project=body.get("skip_project") is True)


class WorkerStartSpec(ProjectChoiceSpec):
    """One click."""

    spec_kind: ClassVar[str] = "worker.start"

    #: The first prompt. Empty: a session that waits for one.
    prompt: str = ""
    #: The worker to run; the computer's default when absent.
    worker: Optional[str] = None
    #: A shipped agent the session runs as, by name.
    agent: Optional[str] = None
    #: What it starts with besides the prompt: its name, instructions, page, and the key it is found again by.
    session: SessionStartSpec = SessionStartSpec()
    #: How the session is used (``ProcessKind``); by default what its item calls for.
    kind: Optional[str] = None
    #: The list the session shows in (``target_typeid_str``), when that is not its item's; empty for none.
    target: Optional[str] = None
    #: Start another session although the item has one.
    fresh: bool = False
    #: Run in this folder: work on a folder, not on an item (a Git review).
    folder: Optional[str] = None
    #: A terminal, or a headless chat; the terminal's palette; the app it was started from.
    pty_mode: bool = True
    theme: Optional[str] = None
    launch_surface: Optional[str] = None


class WorkerStartedSpec(DataSpec):
    """``exists`` is the item's session, running or ended: open it. ``needs_project``: ask, then send the choice."""

    spec_kind: ClassVar[str] = "worker.started"

    status: Literal["started", "exists", "none", "needs_project"]
    process_id: str = ""
    #: With ``needs_project``: the project it comes from on the sender's computer, for the question's words.
    sender_project_id: Optional[str] = None
    sender_project_name: Optional[str] = None
