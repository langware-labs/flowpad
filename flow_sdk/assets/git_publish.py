"""The contract of publishing one file-backed asset into its project's hub repo."""

from __future__ import annotations

from pydantic import ConfigDict, field_validator

from flow_sdk._compat import StrEnum
from flow_sdk.schema.data_spec import DataSpec


class AssetPublishCode(StrEnum):
    NOT_GIT_BACKED = "not_git_backed"
    # The project's folder is not on this computer, so there is nothing here to publish.
    NO_FOLDER = "no_folder"
    PROJECT_NOT_PUBLISHED = "project_not_published"
    # No longer raised by a publish (the hub repo needs neither GitHub nor a
    # pushed branch); kept only while ui/ still branches on these wire codes.
    GITHUB_NOT_CONNECTED = "github_not_connected"
    BRANCH_AHEAD = "branch_ahead"
    HUB_PUBLISH_FAILED = "hub_publish_failed"
    # The hub refused the request (4xx): retrying cannot help, its reason says what to change.
    HUB_REJECTED = "hub_rejected"
    ASSET_CONFLICT = "asset_conflict"
    # The project is a git checkout and its history is what deploys: commit (and push) first.
    NOT_COMMITTED = "not_committed"
    NOT_PUSHED = "not_pushed"


class PublishFailure(DataSpec):
    """What a publish code means over HTTP, and what the person should DO."""

    status: int
    remedy: str


#: One table, beside the codes it describes, because the share action, the agent
#: deploy action and the CLI all answer the same question and a second copy
#: drifts. The remedy matters as much as the status: "Asset has no owning
#: Project" names the problem and leaves the reader stuck, which is how a deploy
#: button ends up looking broken.
_PUBLISH_FAILURE: dict[AssetPublishCode, PublishFailure] = {
    AssetPublishCode.NOT_GIT_BACKED: PublishFailure(
        status=400, remedy="Create it inside a project — publishing goes through that project's repository."
    ),
    AssetPublishCode.NO_FOLDER: PublishFailure(status=409, remedy="Set the project up on this computer first."),
    AssetPublishCode.PROJECT_NOT_PUBLISHED: PublishFailure(
        status=409, remedy="Publish its project first — the asset travels inside that repository."
    ),
    AssetPublishCode.GITHUB_NOT_CONNECTED: PublishFailure(
        status=409,
        remedy="Publishing pushes the asset to its project's repository, so the connection must exist first.",
    ),
    AssetPublishCode.BRANCH_AHEAD: PublishFailure(status=409, remedy="Push the project's branch first."),
    AssetPublishCode.HUB_PUBLISH_FAILED: PublishFailure(
        status=502, remedy="The hub could not accept it; try again shortly."
    ),
    AssetPublishCode.HUB_REJECTED: PublishFailure(status=409, remedy="Fix what the hub reported, then try again."),
    AssetPublishCode.ASSET_CONFLICT: PublishFailure(
        status=409,
        remedy="Keep one version, yours or the published one, then publish again.",
    ),
    AssetPublishCode.NOT_COMMITTED: PublishFailure(
        status=409, remedy="Commit the project's changes (and push them to its remote), then deploy again."
    ),
    AssetPublishCode.NOT_PUSHED: PublishFailure(
        status=409, remedy="Push the project's commits to its remote, then deploy again."
    ),
}

#: A code with no row is a fault we did not anticipate, so it reads as one.
_UNKNOWN_FAILURE = PublishFailure(status=500, remedy="")


def publish_failure(code: AssetPublishCode) -> PublishFailure:
    """The status and remedy for a publish code."""
    return _PUBLISH_FAILURE.get(code, _UNKNOWN_FAILURE)


class AssetPublishError(RuntimeError):
    """Typed, intentionally secret-free asset publication failure."""

    def __init__(self, code: AssetPublishCode, message: str, *, data: dict | None = None, status: int | None = None):
        super().__init__(message)
        self.code = code
        self.data = data or {}
        #: Set when the status comes from upstream (the hub's own 4xx), not from the code's row.
        self._status = status

    @classmethod
    def from_hub(cls, exc, what: str, *, data: dict | None = None) -> "AssetPublishError":
        """A hub failure, keeping the hub's reason and the status that names whose fault it is.

        A refusal (4xx) is ``HUB_REJECTED`` with the hub's own sentence; only offline / a broken
        hub is ``HUB_PUBLISH_FAILED`` — the one case where "try again shortly" is true.
        """
        from flow_sdk.schema.data_spec.hub_failure_spec import HubFailureKind  # noqa: PLC0415

        retryable = exc.kind in (HubFailureKind.OFFLINE, HubFailureKind.SERVER_ERROR)
        code = AssetPublishCode.HUB_PUBLISH_FAILED if retryable else AssetPublishCode.HUB_REJECTED
        return cls(
            code,
            f"{what}: {exc.user_message()}",
            data={**(data or {}), **exc.envelope_data, "error_code": code.value},
            status=exc.http_status,
        )

    @property
    def status_code(self) -> int:
        """The HTTP status this failure deserves.

        On the exception rather than looked up per call site, matching
        `ProjectPublishBlocked` — which `share_action` already handles that way,
        in the same function.
        """
        return self._status or publish_failure(self.code).status

    @property
    def remedy(self) -> str:
        """One sentence telling the reader what to do. Empty when there is none."""
        return publish_failure(self.code).remedy

    @property
    def actionable(self) -> str:
        """The failure and its remedy in one sentence a person can act on."""
        return f"{self} — {self.remedy}" if self.remedy else str(self)


class GitAuthor(DataSpec):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    email: str
    typeid: str | None = None

    @field_validator("name", "email", "typeid")
    @classmethod
    def _safe_commit_identity(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value or any(ord(ch) < 32 for ch in value) or any(ch in value for ch in "<>\n\r"):
            raise ValueError("Git author identity contains forbidden characters")
        return value


class AssetPublishResult(DataSpec):
    project: dict
    asset: dict
    git: dict
    local_cache_warning: str | None = None


__all__ = [
    "AssetPublishCode",
    "AssetPublishError",
    "AssetPublishResult",
    "GitAuthor",
]
