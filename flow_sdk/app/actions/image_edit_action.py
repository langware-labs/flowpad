"""``image-edit`` action — what the smart image editor asks of this machine.

One POST, the step in ``op``:

- ``versions`` — the image's history: ``v1`` is the file as it was first edited, each kept edit adds one.
- ``edit`` — draws the options through the user's ``image.edit`` endpoint; nothing is kept yet.
- ``keep`` — one drawn option becomes the next version.
- ``save`` — the current version is written as a new file next to the image, or over it.
- ``delete`` — a kept version (never ``v1``) is removed, file and all; its children hang off its parent.

The history lives beside the image in ``.flowpad-edits/<file name>/`` (``versions.json``, the options,
the masks), so it travels with the folder and is never in a database.
"""

from __future__ import annotations

import asyncio
import base64
import json
import shutil
import time
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from flow_sdk.actions import action
from flow_sdk.endpoint_call import call
from flow_sdk.endpoint_call.errors import EndpointCallError
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiResponse, ApiSuccessResponse
from flow_sdk.schema.data_spec.media_spec import IMAGE_EDIT, ImageEditRequest

EDITS = ".flowpad-edits"


def publish(source: Path, target: Path) -> None:
    """Copy ``source`` to ``target``, readable by everyone like any other file in the folder (an upload lands 0600)."""
    shutil.copyfile(source, target)
    target.chmod(0o644)


def history_dir(image: Path) -> Path:
    return image.parent / EDITS / image.name


def read_versions(image: Path) -> list[dict[str, Any]]:
    """The versions of ``image``, oldest first; a never-edited image is its own ``v1``."""
    index = history_dir(image) / "versions.json"
    if index.is_file():
        return json.loads(index.read_text())
    return [{"v": 1, "file": str(image), "label": "original", "parent": 0}]


def write_versions(image: Path, versions: list[dict[str, Any]]) -> None:
    folder = history_dir(image)
    folder.mkdir(parents=True, exist_ok=True)
    first = versions[0]
    if first["file"] == str(image):  # keep the original apart before anything writes over the image
        kept = folder / f"v1{image.suffix}"
        if not kept.exists():
            publish(image, kept)
        first["file"] = str(kept)
    (folder / "versions.json").write_text(json.dumps(versions, indent=2))


def image_of(body: dict[str, Any]) -> Path:
    raw = str(body.get("image") or "")
    image = Path(raw).expanduser()
    if not raw or not image.is_absolute() or not image.is_file():
        raise HTTPException(status_code=400, detail=f"image not found: {raw}")
    return image


def keep(image: Path, option: str, label: str) -> list[dict[str, Any]]:
    versions = read_versions(image)
    folder = history_dir(image)
    source = Path(option)
    if source.parent != folder:
        raise HTTPException(status_code=400, detail="only an option this editor drew can be kept")
    number = versions[-1]["v"] + 1
    target = folder / f"v{number}{source.suffix}"
    publish(source, target)
    versions.append({"v": number, "file": str(target), "label": label or f"edit {number}",
                     "parent": versions[-1]["v"]})
    write_versions(image, versions)  # moves the original aside in the list as well
    return versions


def save(image: Path, version: int, mode: str) -> str:
    versions = read_versions(image)
    chosen = next((v for v in versions if v["v"] == version), None)
    if chosen is None:
        raise HTTPException(status_code=404, detail=f"no version v{version}")
    source = Path(chosen["file"])
    if mode == "replace":
        write_versions(image, versions)  # the original is copied aside first
        target = image.with_suffix(source.suffix)
    else:
        target = image.with_name(f"{image.stem}-v{version}{source.suffix}")
    publish(source, target)
    return str(target)


def delete(image: Path, version: int) -> list[dict[str, Any]]:
    versions = read_versions(image)
    gone = next((v for v in versions if v["v"] == version), None)
    if gone is None or version == 1:
        raise HTTPException(status_code=400, detail=f"v{version} cannot be deleted")
    folder = history_dir(image)
    file = Path(gone["file"])
    if file.parent == folder:  # only a file this editor wrote
        file.unlink(missing_ok=True)
    versions = [v for v in versions if v["v"] != version]
    for v in versions:
        if v["parent"] == version:
            v["parent"] = gone["parent"]
    write_versions(image, versions)
    return versions


async def edit(image: Path, body: dict[str, Any]) -> dict[str, Any]:
    folder = history_dir(image)
    folder.mkdir(parents=True, exist_ok=True)
    versions = read_versions(image)
    base = Path(versions[-1]["file"]) if versions[-1]["v"] > 1 else image
    mask = ""
    if body.get("mask_png"):
        mask_file = folder / f"mask-{time.strftime('%Y%m%d-%H%M%S')}.png"
        mask_file.write_bytes(base64.b64decode(str(body["mask_png"]).split(",")[-1]))
        mask = str(mask_file)
    request = {
        "image": str(base), "operation": body.get("operation") or "edit", "instruction": body.get("instruction") or "",
        "mask": mask, "image_size": body.get("image_size") or "1K", "n": int(body.get("n") or 1),
        "background": body.get("background") or "opaque", "aspect_ratio": body.get("aspect_ratio") or "",
    }
    try:
        result = await call(IMAGE_EDIT, ImageEditRequest.model_validate(request).model_dump(), out_dir=folder)
    except EndpointCallError as error:
        return {"ok": False, "reason": error.reason, "error": error.message}
    except ValueError as error:
        return {"ok": False, "reason": "invalid_request", "error": str(error)[:300]}
    return {"ok": True, "files": result.files, "base": str(base), "mask": mask, "model": result.model,
            "region_mode": result.region_mode}


@action.all(action_name="image-edit", methods=["post"], types="all")
async def image_edit(request) -> ApiResponse:
    body = (await get_current_request_info().get_post_data()) or {}
    op = body.get("op") or "versions"
    image = image_of(body)
    if op == "versions":
        return ApiSuccessResponse(data={"versions": read_versions(image)})
    if op == "edit":
        return ApiSuccessResponse(data=await edit(image, body))
    if op == "keep":
        return ApiSuccessResponse(data={"versions": await asyncio.to_thread(
            keep, image, str(body.get("option") or ""), body.get("label") or "")})
    if op == "save":
        return ApiSuccessResponse(data={"file": await asyncio.to_thread(
            save, image, int(body.get("version") or 0), body.get("mode") or "new")})
    if op == "delete":
        return ApiSuccessResponse(data={"versions": await asyncio.to_thread(
            delete, image, int(body.get("version") or 0))})
    raise HTTPException(status_code=400, detail=f"unknown op: {op}")
