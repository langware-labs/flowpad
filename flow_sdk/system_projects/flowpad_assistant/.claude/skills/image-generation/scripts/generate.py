"""Make one picture from a description, or change one, through the Flowpad media endpoint (``flow_sdk.endpoint_call``).

Usage: python3 generate.py "<description>" [--aspect 16:9] [--ref <image>]... [--out <folder>]
       python3 generate.py "<the change>" --edit <image> [--operation erase|remove_background|restyle|upscale]
                                          [--size 1K|2K|4K]

An edit is kept in the image's history (the smart image editor shows it as the next version) and written next
to the image as ``<name>-v<n>.<ext>``; ``path`` is that file.

Prints one JSON line: {"ok": true, "path": ..., "model": ...} or {"ok": false, "reason": ..., "error": ...}.
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from flow_sdk.endpoint_call import call
from flow_sdk.endpoint_call.errors import EndpointCallError
from flow_sdk.schema.data_spec.media_spec import IMAGE_GENERATE

MODEL = "gemini-nano-banana-3"


def say(answer: dict) -> None:
    sys.stdout.write(json.dumps(answer) + "\n")
    sys.exit(0 if answer.get("ok") else 1)


def edit(args: argparse.Namespace) -> None:
    try:
        from flow_sdk.app.actions import image_edit_action as editor  # noqa: PLC0415
    except ImportError:
        say({"ok": False, "reason": "unavailable", "error": "this Flowpad version cannot edit images yet"})
    draw, keep, save = editor.edit, editor.keep, editor.save

    image = Path(args.edit).expanduser().resolve()
    if not image.is_file():
        say({"ok": False, "reason": "invalid_request", "error": f"image not found: {args.edit}"})
    body = {"operation": args.operation, "instruction": args.description, "image_size": args.size, "n": 1}
    drawn = asyncio.run(draw(image, body))
    if not drawn["ok"]:
        say(drawn)
    label = "no background" if args.operation == "remove_background" else args.description[:24]
    versions = keep(image, drawn["files"][0], label)
    say({"ok": True, "path": save(image, versions[-1]["v"], "new"), "version": versions[-1]["v"],
         "model": drawn["model"]})


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("description", nargs="?", default="")
    parser.add_argument("--aspect", default="")
    parser.add_argument("--ref", action="append", default=[])
    parser.add_argument("--out", default="generated-images")
    parser.add_argument("--edit", default="", help="the image to change")
    parser.add_argument("--operation", default="edit")
    parser.add_argument("--size", default="1K")
    args = parser.parse_args()
    if args.edit:
        edit(args)
    request = {"prompt": args.description, "model": MODEL, "aspect_ratio": args.aspect, "reference_images": args.ref}
    Path(args.out).mkdir(parents=True, exist_ok=True)
    try:
        result = asyncio.run(call(IMAGE_GENERATE, request, out_dir=args.out))
    except EndpointCallError as error:
        sys.stdout.write(json.dumps({"ok": False, "reason": error.reason, "error": str(error)[:400]}) + "\n")
        sys.exit(1)
    sys.stdout.write(json.dumps({"ok": True, "path": result.files[0], "model": result.model}) + "\n")


if __name__ == "__main__":
    main()
