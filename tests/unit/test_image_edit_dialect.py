"""The image.edit dialect for Vertex: what goes on the wire, and how a refusal is read."""

import base64

import pytest

from flow_sdk.endpoint_call.errors import EndpointCallError
from flow_sdk.external_apis.image.vertex_edit import instruction_of, refusal_of, to_wire
from flow_sdk.schema.data_spec.endpoint_capability import CAPABILITIES
from flow_sdk.schema.data_spec.media_spec import IMAGE_EDIT, ImageEditRequest, estimate_usd

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg=="
)


def _files(tmp_path):
    image, mask = tmp_path / "sea.png", tmp_path / "mask.png"
    image.write_bytes(PNG)
    mask.write_bytes(PNG)
    return str(image), str(mask)


def test_image_edit_is_a_capability():
    assert CAPABILITIES[IMAGE_EDIT][0] is ImageEditRequest


def test_a_masked_edit_sends_image_then_mask_then_words(tmp_path):
    image, mask = _files(tmp_path)
    wire = to_wire(ImageEditRequest(image=image, mask=mask, instruction="a sunset sky", image_size="2K"))
    parts = wire["contents"][0]["parts"]
    assert parts[0]["inlineData"]["mimeType"] == "image/png"
    assert parts[1]["imageMetadata"] == {"referenceType": "MASK"}
    assert parts[2]["text"].startswith("a sunset sky") and "only the masked area" in parts[2]["text"]
    assert wire["generationConfig"]["imageConfig"]["imageSize"] == "2K"
    assert wire["generationConfig"]["responseModalities"] == ["IMAGE"]


def test_remove_background_asks_for_a_transparent_png(tmp_path):
    image, _mask = _files(tmp_path)
    config = to_wire(ImageEditRequest(image=image, operation="remove_background"))["generationConfig"]["imageConfig"]
    assert config["background"] == "TRANSPARENT"
    assert config["imageOutputOptions"] == {"mimeType": "image/png"}


def test_an_edit_without_words_is_refused_before_any_call(tmp_path):
    image, _mask = _files(tmp_path)
    with pytest.raises(EndpointCallError) as caught:
        instruction_of(ImageEditRequest(image=image, operation="edit"))
    assert caught.value.reason == "invalid_request"


def test_a_mask_must_be_a_png(tmp_path):
    image, _mask = _files(tmp_path)
    jpeg = tmp_path / "mask.jpg"
    jpeg.write_bytes(PNG)
    with pytest.raises(EndpointCallError):
        to_wire(ImageEditRequest(image=image, mask=str(jpeg), instruction="x"))


def test_a_refusal_is_read_from_the_finish_reason_or_the_prompt_feedback():
    assert refusal_of({"candidates": [{"finishReason": "IMAGE_SAFETY"}]}) == "IMAGE_SAFETY"
    assert refusal_of({"promptFeedback": {"blockReason": "PROHIBITED_CONTENT"}}) == "PROHIBITED_CONTENT"
    assert refusal_of({"candidates": [{"finishReason": "STOP"}]}) == ""


def test_the_price_grows_with_size_and_options():
    assert estimate_usd("1K", 1) == 0.034
    assert estimate_usd("2K", 3) == pytest.approx(0.153)
    assert estimate_usd("8K", 1) == estimate_usd("4K", 1)
