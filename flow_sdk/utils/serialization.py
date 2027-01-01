import json
from datetime import datetime, timezone
from typing import Any

import dpath
from pydantic_core import from_json

# A transcript's lines are long: the default 4 KB buffer puts each together from many reads.
TRANSCRIPT_BUFFER = 256 * 1024


def type_safe_json(jsonable_object, **kwargs):
    from fastapi.encoders import jsonable_encoder

    exclude_none = kwargs.pop("exclude_none", True)
    return jsonable_encoder(jsonable_object, exclude_none=exclude_none, **kwargs)


def type_safe_json_dumps(jsonable_object, indent=0, **kwargs):
    return json.dumps(type_safe_json(jsonable_object, **kwargs), indent=indent)


def loads_line(line: bytes) -> Any:
    """``json.loads``, about four times faster: a first chat list reads hundreds of MB of transcripts.
    A line the fast parser refuses (a lone surrogate) is left to ``json``, so what counts as valid is unchanged."""
    try:
        return from_json(line)
    except ValueError:
        return json.loads(line.decode("utf-8"))


def iso_to_datetime(iso: datetime | str) -> datetime:
    if isinstance(iso, datetime):
        return iso
    # Python 3.10 doesn't support the 'Z' UTC suffix in fromisoformat
    if isinstance(iso, str) and iso.endswith("Z"):
        iso = iso[:-1] + "+00:00"
    return datetime.fromisoformat(iso)


def epoch_to_iso_utc(epoch: float | int) -> str:
    """A Unix epoch as the canonical aware-UTC ISO string (``+00:00`` form).

    The one epoch→ISO conversion — drivers kept re-writing this inline
    (slack's private ``_iso``, hackernews, telegram) and the whole point of a
    canonical time form is that nobody formats it independently.
    """
    return datetime.fromtimestamp(float(epoch), tz=timezone.utc).isoformat()


def iso_to_utc(iso: datetime | str | None) -> datetime | None:
    """``iso`` as an aware UTC datetime, or None when it is absent/unparseable.

    The forgiving twin of :func:`iso_to_datetime`, for the many callers that
    hold an optional timestamp of unknown provenance and want a comparable value
    or nothing. Both halves are the part that kept getting rewritten: tolerating
    a ``Z`` suffix (3.10's ``fromisoformat`` rejects it), and reading a NAIVE
    timestamp as UTC rather than local — which is what every stored timestamp in
    this repo means.
    """
    if iso is None or iso == "":
        return None
    try:
        parsed = iso_to_datetime(iso)
    except (ValueError, TypeError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def now_epoch_ms() -> int:
    """Current UTC time in the entity activity fields' epoch-ms wire format."""
    return int(datetime.now(timezone.utc).timestamp() * 1000)


def starlett_query_brackets_to_dict(bracket_dict):
    """
    axios send bracket notation in get param, stalert knows how to parse it paritally
    Convert a flat dictionary to a nested dictionary.
    The keys are assumed to be with square brackets separating nested levels.
    For example, the key "a[b][c]" will be converted to {"a": {"b": {"c": value}}}.
    Also supports list indices in the key.
    For example, "a[0][1]" will be converted to {"a": [[None, value]]}.
    """
    nested_dict = {}
    for key, value in bracket_dict.items():
        keys = key.replace("]", "").replace("[", "/").strip("/").split("/")
        dpath.new(nested_dict, keys, value)
    return nested_dict
