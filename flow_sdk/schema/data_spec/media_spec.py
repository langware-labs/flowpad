"""Image and video generation as values: what is asked for, and the files that come back.

One pair per capability. The capability is named by a KIND (``image.generate``,
``video.generate``) -- the word a hub ``APIEndpoint`` root is tagged with -- and typed by its
request and result here. A vendor's own words (``createTask``, ``generateContent``,
``responseModalities``) stop at its dialect in ``external_apis``; nothing above spells them.

``model`` is the vendor's own model name, and the one field that is not portable: empty means
the dialect's default.
"""

from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import Field

from flow_sdk.schema.data_spec.spec import DataSpec

IMAGE_GENERATE = "image.generate"
#: Changing an image that exists: by instruction, inside a mask, or one of the named operations.
IMAGE_EDIT = "image.edit"
VIDEO_GENERATE = "video.generate"
#: Hosting a local file where a vendor can fetch it. A dialect uses it for a request's local
#: files (a video's key frames); nothing above the dialects calls it.
FILE_UPLOAD = "file.upload"


class ImageRequest(DataSpec):
    spec_kind: ClassVar[str] = "image.request"

    prompt: str = Field(min_length=1)
    model: str = ""
    #: ``"16:9"``, ``"1:1"``; empty leaves it to the model.
    aspect_ratio: str = ""
    #: Local image files the model should follow (a logo, a character, a style).
    reference_images: list[str] = []


class ImageResult(DataSpec):
    spec_kind: ClassVar[str] = "image.result"

    #: Absolute paths of the images written, in the order the model gave them.
    files: list[str]
    model: str = ""
    #: The APIEndpoint that answered, as ``api_endpoint-<id>``.
    endpoint: str = ""
    latency_ms: float = 0.0


ImageOperation = Literal[
    "edit", "inpaint", "erase", "remove_background", "restyle", "expand", "upscale", "text_edit"
]
ImageSize = Literal["1K", "2K", "4K"]


class ImageEditRequest(DataSpec):
    """One change to one image. Vendor-neutral: the operation names the intent, the region is a mask
    (white = change, black = keep, the image's own size), and references carry their role."""

    spec_kind: ClassVar[str] = "image.edit.request"

    #: The local image to change.
    image: str = Field(min_length=1)
    operation: ImageOperation = "edit"
    #: What to change, in words. Optional only for an operation that says it all (erase, remove_background).
    instruction: str = ""
    #: A local PNG: white where the image may change. Empty: the whole image.
    mask: str = ""
    #: Local images the change should follow, each with its role (``style``, ``subject``, ``object``).
    references: list[dict[str, str]] = []
    model: str = ""
    aspect_ratio: str = ""
    image_size: ImageSize = "1K"
    #: How many options to draw.
    n: int = Field(default=1, ge=1, le=4)
    #: ``transparent`` asks for a PNG with an alpha channel.
    background: Literal["opaque", "transparent"] = "opaque"


class ImageEditResult(DataSpec):
    spec_kind: ClassVar[str] = "image.edit.result"

    #: Absolute paths of the options written, one per option drawn.
    files: list[str]
    model: str = ""
    #: How the region was honoured: ``mask`` (sent to the model as a mask), ``instruction`` (words only).
    region_mode: Literal["mask", "instruction"] = "instruction"
    endpoint: str = ""
    latency_ms: float = 0.0


#: Published price of one 1K image on Nano Banana 3, and what a size costs relative to it.
IMAGE_USD_1K = 0.034
SIZE_FACTOR: dict[str, float] = {"1K": 1.0, "2K": 1.5, "4K": 3.4}


def estimate_usd(image_size: str = "1K", n: int = 1) -> float:
    """What drawing ``n`` options at ``image_size`` is expected to cost, before the call."""
    return round(IMAGE_USD_1K * SIZE_FACTOR.get(image_size, max(SIZE_FACTOR.values())) * max(n, 1), 4)


class VideoRequest(DataSpec):
    spec_kind: ClassVar[str] = "video.request"

    prompt: str = Field(min_length=1)
    model: str = ""
    duration_s: int = Field(default=5, ge=1, le=60)
    #: ``"720p"``, ``"768p"``; empty takes the model's default.
    resolution: str = ""
    aspect_ratio: str = "16:9"
    audio: bool = False
    #: The frames the clip starts and ends on: a local image file, or the public URL of one that is
    #: already hosted. What a vendor cannot take as given, its dialect converts (a file is hosted
    #: through the same endpoint, ``file.upload``) or refuses.
    first_frame: str = ""
    last_frame: str = ""


class VideoResult(DataSpec):
    spec_kind: ClassVar[str] = "video.result"

    #: Absolute path of the clip written.
    file: str
    model: str = ""
    endpoint: str = ""
    #: The vendor's id for the job that made it: what to look up when a call was cut short.
    job_id: str = ""
    latency_ms: float = 0.0


def is_url(frame: str) -> bool:
    return frame.startswith(("http://", "https://"))


__all__ = [
    "FILE_UPLOAD",
    "IMAGE_EDIT",
    "IMAGE_GENERATE",
    "IMAGE_USD_1K",
    "SIZE_FACTOR",
    "VIDEO_GENERATE",
    "ImageEditRequest",
    "ImageEditResult",
    "ImageOperation",
    "ImageRequest",
    "ImageResult",
    "VideoRequest",
    "VideoResult",
    "estimate_usd",
    "is_url",
]
