"""Google Vertex dialect for image edits: our ``ImageEditRequest`` to ``generateContent``.

The image to change goes first, then its mask (Nano Banana 3 reads a PNG part tagged
``imageMetadata.referenceType: MASK``, white = change), then the references, then the words. Each
option is its own call, drawn in parallel. Vertex's words stop at this file, as in ``vertex.py``.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from flow_sdk.endpoint_call.dialect import read_image
from flow_sdk.endpoint_call.errors import EndpointCallError
from flow_sdk.external_apis.image.vertex import images_of, path_for
from flow_sdk.schema.data_spec.io.names import ext_for_media
from flow_sdk.schema.data_spec.media_spec import IMAGE_EDIT, ImageEditRequest, ImageEditResult

KIND = IMAGE_EDIT
HOSTS = ("aiplatform.googleapis.com",)
DEFAULT_MODEL = "gemini-nano-banana-3"

#: What each operation asks for when the person gave no words of their own, and the rule every
#: masked edit adds so the model leaves the rest alone.
_SAID = {
    "erase": "Remove what is in the masked area and fill it with what would naturally be behind it.",
    "remove_background": "Remove the background. Keep only the main subject.",
    "expand": "Extend the image outward, continuing the scene naturally.",
    "upscale": "Redraw this image at a higher resolution without changing anything in it.",
}
_KEEP = " Change only the masked area; keep everything else exactly as it is."
#: Answers that mean the vendor would not draw it, rather than that something broke.
_REFUSALS = {"SAFETY", "IMAGE_SAFETY", "PROHIBITED_CONTENT", "IMAGE_PROHIBITED_CONTENT", "BLOCKLIST", "RECITATION",
             "IMAGE_RECITATION", "SPII"}


def instruction_of(request: ImageEditRequest) -> str:
    said = request.instruction.strip() or _SAID.get(request.operation, "")
    if not said:
        raise EndpointCallError("invalid_request", f"Say what to change: {request.operation} needs an instruction")
    return said + (_KEEP if request.mask else "")


def to_wire(request: ImageEditRequest) -> dict[str, Any]:
    _file, mime, data = read_image(request.image, "image to edit")
    parts: list[dict[str, Any]] = [{"inlineData": {"mimeType": mime, "data": data}}]
    if request.mask:
        _mask, mask_mime, mask_data = read_image(request.mask, "mask")
        if mask_mime != "image/png":
            raise EndpointCallError("invalid_request", "A mask is a PNG (white = change)")
        parts.append({"inlineData": {"mimeType": mask_mime, "data": mask_data},
                      "imageMetadata": {"referenceType": "MASK"}})
    for reference in request.references:
        _ref, ref_mime, ref_data = read_image(reference.get("path", ""), "reference image")
        parts.append({"inlineData": {"mimeType": ref_mime, "data": ref_data}})
    parts.append({"text": instruction_of(request)})
    image_config: dict[str, Any] = {"imageSize": request.image_size}
    if request.aspect_ratio:
        image_config["aspectRatio"] = request.aspect_ratio
    if request.background == "transparent" or request.operation == "remove_background":
        image_config["background"] = "TRANSPARENT"
        image_config["imageOutputOptions"] = {"mimeType": "image/png"}
    return {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseModalities": ["IMAGE"], "imageConfig": image_config}}


def refusal_of(body: Any) -> str:
    """The vendor's reason when it answered but would not draw, else ``""``."""
    if not isinstance(body, dict):
        return ""
    blocked = (body.get("promptFeedback") or {}).get("blockReason")
    if blocked:
        return str(blocked)
    for candidate in body.get("candidates") or []:
        reason = str((candidate or {}).get("finishReason") or "")
        if reason in _REFUSALS:
            return reason
    return ""


async def _one(request: ImageEditRequest, transport, wire: dict[str, Any], model: str) -> tuple[Any, list]:
    body = await transport.send("POST", path_for(model), json=wire, repeatable=True)
    refused = refusal_of(body)
    if refused:
        raise EndpointCallError("refused", f"Google refused this edit ({refused.lower().replace('_', ' ')})")
    return body, images_of(body)


async def run(request: ImageEditRequest, transport, out_dir: Path) -> ImageEditResult:
    model = request.model or DEFAULT_MODEL
    wire = await asyncio.to_thread(to_wire, request)
    answers = await asyncio.gather(*(_one(request, transport, wire, model) for _ in range(request.n)))
    stamp = time.strftime("%Y%m%d-%H%M%S")

    def write() -> list[str]:
        files: list[str] = []
        for option, (_body, images) in enumerate(answers, start=1):
            mime, data = images[-1]
            file = out_dir / f"edit-{stamp}-{option}{ext_for_media(mime)}"
            file.write_bytes(data)
            files.append(str(file.resolve()))
        return files

    files = await asyncio.to_thread(write)
    version = str(answers[0][0].get("modelVersion") or model)
    return ImageEditResult(files=files, model=version, region_mode="mask" if request.mask else "instruction")
