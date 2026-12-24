"""The ``tag`` entity's statement actions: a tag's block read and written in one project (``docs/lw.md``).

Which doc and the write itself are ``flow_sdk/lw/by_tag.py``. This adds what the app needs around it: the
project's folder, indexing the doc so it is found by its tag at once, and the answers."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Optional

from flow_sdk.assets.document import DocumentConflict
from flow_sdk.lw import by_tag
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.schema.data_spec.lw_spec import BLOCK_KINDS, LwProblemSpec, RemovedExceptionSpec, TagStatementsSpec

if TYPE_CHECKING:
    from flow_sdk.builtin.tag import Tag


async def read_statements(tag: Tag, project_id: str) -> ApiResponse:
    folder = await _project_folder(project_id)
    if folder is None:
        return _no_project(project_id)
    path = await asyncio.to_thread(by_tag.find_doc, folder, tag.name)
    return ApiSuccessResponse(data=await _statements_of(tag, path))


async def put_statements(
    tag: Tag, project_id: str, kind: str, block: Optional[dict], expected_revision: Optional[str]
) -> ApiResponse:
    if kind not in BLOCK_KINDS:
        return ApiFailResponse(message=f"kind is one of: {', '.join(BLOCK_KINDS)}", status_code=400)
    if not isinstance(block, dict):
        return ApiFailResponse(message="block must be an object", status_code=400)
    title = tag.title or tag.name
    return await _write(tag, project_id, expected_revision, lambda folder: by_tag.put_block(
        folder, tag.name, kind, block, title=title, expected_revision=expected_revision))


async def drop_statements(tag: Tag, project_id: str, expected_revision: Optional[str]) -> ApiResponse:
    return await _write(tag, project_id, expected_revision, lambda folder: by_tag.drop_block(
        folder, tag.name, expected_revision=expected_revision))


async def _write(
    tag: Tag, project_id: str, expected_revision: Optional[str], write: Callable[[Path], by_tag.TagWrite]
) -> ApiResponse:
    from flow_sdk.fs_store.reindex import reindex_paths  # noqa: PLC0415

    if expected_revision is not None and not isinstance(expected_revision, str):
        return ApiFailResponse(message="expected_revision must be a string", status_code=400)
    folder = await _project_folder(project_id)
    if folder is None:
        return _no_project(project_id)
    try:
        done = await asyncio.to_thread(write, folder)
    except DocumentConflict as exc:
        return ApiFailResponse(message=f"The statements of '{tag.name}' changed since they were read", status_code=409,
                               data={"code": "stale_document", "current_revision": exc.current_revision})
    except ValueError as exc:  # the doc's own header cannot be read, so the tag cannot be listed in it
        return ApiFailResponse(message=str(exc), status_code=400, data={"code": "statements_refused", "problems": []})
    if done.problems:
        problems = [LwProblemSpec(path=str(p.path), line=p.line, message=p.message) for p in done.problems]
        return ApiFailResponse(message="\n".join(p.message for p in problems), status_code=400,
                               data={"code": "statements_refused", "problems": problems})
    indexed = await reindex_paths([str(done.path)])
    warnings = [{"error_code": "not_indexed", "message": f"{path} is written but could not be indexed"} for path in indexed.skipped]
    # Read after indexing, which may write the doc's id into it: the revision is the one the next write needs.
    answer = await _statements_of(tag, done.path)
    removed = [RemovedExceptionSpec(statement=s.text, exception=e) for s, e in done.removed]
    return ApiSuccessResponse(data=answer.model_copy(update={"removed_exceptions": removed}), warnings=warnings or None)


async def _project_folder(project_id: str) -> Optional[Path]:
    """The project's folder on this computer, or None."""
    from flow_sdk.builtin.project import Project  # noqa: PLC0415

    project = await Project.get_by_id(project_id) if project_id else None
    folder = Path(project.fs_storage_mount_path) if project and project.fs_storage_mount_path else None
    return folder if folder and folder.is_dir() else None


def _no_project(project_id: str) -> ApiFailResponse:
    message = f"Project {project_id} has no folder on this computer" if project_id else "project_id is required"
    return ApiFailResponse(message=message, status_code=404 if project_id else 400)


async def _statements_of(tag: Tag, path: Optional[Path]) -> TagStatementsSpec:
    from flow_sdk.core.entity.entity_model import Entity  # noqa: PLC0415

    if path is None:
        return TagStatementsSpec(tag=tag.name)
    doc = await asyncio.to_thread(by_tag.read_doc, path, tag.name)
    row = await Entity.get_by_asset_ref(str(path), resolve_containing=False)
    return TagStatementsSpec(
        tag=tag.name,
        kind=doc.block.kind if doc.block else None,
        block=doc.block.spec if doc.block else None,
        path=str(path),
        typeid=str(row.typeid) if row else None,
        revision=doc.revision,
    )
