"""Make one picture from a description through the Flowpad media endpoint (``flow_sdk.endpoint_call``).

Usage: python3 generate.py "<description>" [--aspect 16:9] [--ref <image>]... [--out <folder>]

Prints one JSON line: {"ok": true, "path": ..., "model": ...} or {"ok": false, "reason": ..., "error": ...}.
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from flow_sdk.endpoint_call import call
from flow_sdk.endpoint_call.errors import EndpointCallError
from flow_sdk.schema.data_spec.media_spec import IMAGE_GENERATE, ImageRequest

MODEL = "gemini-nano-banana-3"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("description")
    parser.add_argument("--aspect", default="")
    parser.add_argument("--ref", action="append", default=[])
    parser.add_argument("--out", default="generated-images")
    args = parser.parse_args()
    request = ImageRequest(prompt=args.description, model=MODEL, aspect_ratio=args.aspect, reference_images=args.ref)
    Path(args.out).mkdir(parents=True, exist_ok=True)
    try:
        result = asyncio.run(call(IMAGE_GENERATE, request, out_dir=args.out))
    except EndpointCallError as error:
        sys.stdout.write(json.dumps({"ok": False, "reason": error.reason, "error": str(error)[:400]}) + "\n")
        sys.exit(1)
    sys.stdout.write(json.dumps({"ok": True, "path": result.files[0], "model": result.model}) + "\n")


if __name__ == "__main__":
    main()
