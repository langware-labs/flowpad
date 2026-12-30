"""``data_source/<id>/setup`` and ``…/setup-run`` — one source's setup run — and ``data_source/sign_in``, asked before
there is a source. Setup is the layer above the source (docs/data-management/data-source-layers.md), so the routes live
here and the source imports none of it."""

from __future__ import annotations

from flow_sdk.actions import action
from flow_sdk.builtin.data_source import NO_SETUP_PROJECT, DataSource, SourceStatus
from flow_sdk.ingest.health import ACCESS_DENIED
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse


@action.post(action_name="setup", types=["data_source"])
async def setup_action(self: DataSource) -> ApiResponse:
    """POST /api/v1/graph/data_source/{id}/setup — set THIS source up: its node of its project's setup
    tree (what its driver needs — a connection, credential values — then its stages, or Verify). The
    questions come to the app; answers at once with the run's address, which a screen claims."""
    from flow_sdk.builtin.project_setup import start_source_setup  # noqa: PLC0415
    from flow_sdk.core.wizard.first_run import FirstRunPending  # noqa: PLC0415

    project = await self.setup_project()
    if project is None and not await self._signs_in():
        return ApiFailResponse(message=NO_SETUP_PROJECT, status_code=409)
    # A credential the last check refused may have been fixed at the provider since (a reinstalled app
    # keeps its token): check once more, so only one still refused is asked again.
    if self.status == SourceStatus.SETUP.value and self.error_code == ACCESS_DENIED:
        await self.verify()
    try:
        run = await start_source_setup(self, project)
    except FirstRunPending as exc:
        return ApiFailResponse(message=str(exc), status_code=412, data={"error_code": exc.code})
    return ApiSuccessResponse(data={"run": run})


@action.get(action_name="setup-run", types=["data_source"])
async def setup_run_action(self: DataSource) -> ApiResponse:
    """GET /api/v1/graph/data_source/{id}/setup-run — whether this source's setup is running, and its
    tree so far. A source no project holds has no run: ``{run: "", running: false, tree: null}``."""
    from flow_sdk.builtin.project_setup import source_setup_run  # noqa: PLC0415

    project = await self.setup_project()
    if project is None and not await self._signs_in():
        return ApiSuccessResponse(data={"run": "", "running": False, "tree": None})
    return ApiSuccessResponse(data=source_setup_run(self, project))


@action.post(action_name="sign_in", types=["data_source"])
async def sign_in_action(cls) -> ApiResponse:
    """POST /api/v1/graph/data_source/sign_in — what the add form asks before its fields, so they can be picked
    from what the sign-in sees: ``{"provider", "offer", "owner", "answer"?}`` → ``SignInQuestionSpec``. An
    ``answer`` (a way's own, ``one_of_answer`` a line) is stored first. The body carries it, never a URL."""
    from flow_sdk.builtin.credential_service import CredentialError  # noqa: PLC0415
    from flow_sdk.builtin.project_setup import source_sign_in  # noqa: PLC0415

    body = await DataSource._body()
    try:
        question = await source_sign_in(
            str(body.get("provider") or ""),
            str(body.get("offer") or ""),
            body.get("owner") or None,
            str(body.get("answer") or ""),
        )
    except CredentialError as exc:
        return ApiFailResponse(message=str(exc))
    return ApiSuccessResponse(data=question.model_dump(mode="json"))
