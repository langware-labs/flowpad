"""Small field types shared across the specs.

``NonBlank`` was defined five times, character for character, in
``compute_op_spec``, ``mcp_spec``, ``source_item_spec``, ``trigger_spec`` and
``wizard_spec``. Five copies of one constraint is five chances for one of them
to drift — and a blank name is exactly the value each of those specs exists to
refuse, so it is the same rule every time.

(``sources/values/_types.py`` keeps its own, slightly weaker one: no
``strip_whitespace``. That is a different contract, so it stays separate.)
"""

from __future__ import annotations

import types
import typing
from typing import Annotated, Any, Union, get_args, get_origin

from pydantic import StringConstraints

#: A name that is a HANDLE — an address segment, a ``requires`` entry, an error
#: ref. A blank one would collapse two things onto one node.
NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]



def unwrap_annotation(annotation: Any) -> Any:
    """Peel ``Optional`` and ``Annotated`` down to the core type, repeatedly."""
    while True:
        origin = get_origin(annotation)
        if origin in (Union, types.UnionType):
            args = [a for a in get_args(annotation) if a is not type(None)]
            if len(args) != 1:
                return annotation
            annotation = args[0]
        elif origin is typing.Annotated:
            annotation = get_args(annotation)[0]
        else:
            return annotation


__all__ = ["NonBlank", "unwrap_annotation"]
