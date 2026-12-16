"""The shape of one saved version of a deployed project (``core/compute/project_versions``)."""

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
