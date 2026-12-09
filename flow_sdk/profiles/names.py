"""Which instances are profiles. No imports: instance settings read this while they are built."""

from __future__ import annotations

import re

#: The default profile — the instance the desktop app starts and owns.
DEFAULT_PROFILE = "prod"
_ADDED = re.compile(rf"^{DEFAULT_PROFILE}-([1-9][0-9]*)$")


def profile_number(name: str) -> int | None:
    """1 for the default profile, ``n`` for ``prod-<n>``, None for any other instance."""
    if name == DEFAULT_PROFILE:
        return 1
    match = _ADDED.match(name or "")
    return int(match.group(1)) if match else None


def is_profile(name: str) -> bool:
    """A profile is another account on the same machine: every profile shares the default
    profile's project folders (``~/Flowpad workspace``, ``~/Flowpad``, ``~/docs``)."""
    return profile_number(name) is not None
