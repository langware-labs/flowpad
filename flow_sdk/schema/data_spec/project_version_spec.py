"""One saved version of a deployed project (``core/compute/project_versions``), and the update that brings one."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from flow_sdk.schema.data_spec.spec import DataSpec


class ProjectVersionState(StrEnum):
    #: Delivered to this machine, not running yet.
    SAVED = "saved"
    #: The one whose files are in the project's folder.
    RUNNING = "running"
    #: Ran here before the running one.
    REPLACED = "replaced"


class ProjectVersionSpec(DataSpec):
    """``version.json`` beside a version's ``project.zip``."""

    spec_kind = "deployment.project_version"

    project_id: str
    number: int
    #: The commit its files are at.
    commit: str
    state: ProjectVersionState = ProjectVersionState.SAVED
    saved_at: datetime


class PendingUpgradeSpec(DataSpec):
    """An update of a deployment asked for and not finished, as the hub tells it (its ``PendingUpgrade``)."""

    spec_kind = "deployment.pending_upgrade"

    #: Names this one upgrade: "Update now" sends it back, so a newer publish is not run in its place.
    send_id: str = ""
    commit: str = ""
    #: None while the machine's Flowpad is too old to keep versions: it is updated first.
    version: ProjectVersionSpec | None = None
    #: Waits only for the answer being given, not for ten quiet minutes.
    now: bool = False
    asked_at: datetime
    #: Set once the version is being changed.
    started_at: datetime | None = None


class LocalVersionSpec(DataSpec):
    """What this computer's copy of a deployment's project has that its machine does not run."""

    spec_kind = "deployment.local_version"

    #: This computer's commit; empty when the project is not a git checkout.
    commit: str = ""
    #: Commits (outside git: changed agent folders) the machine lacks; None when this computer cannot tell.
    newer: int | None = None
    #: Changed files no commit holds, and commits the project's own remote lacks: a publish refuses either.
    uncommitted: int = 0
    unpushed: int = 0
