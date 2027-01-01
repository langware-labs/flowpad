import base64
import json
import logging
import re
import traceback
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, ValidationError, field_validator

from flow_sdk._compat import StrEnum
from flow_sdk.flowpad_types.enums import ExpansionType


class QueryOp(Enum):
    OR = "$OR"
    AND = "$AND"
    EQ = "$EQ"
    NE = "$NE"
    GT = "$GT"
    GE = "$GE"
    LT = "$LT"
    LE = "$LE"
    IN = "$IN"
    NIN = "$NIN"
    LIKE = "$LIKE"
    IS_NULL = "$IS_NULL"
    IS_NOT_NULL = "$IS_NOT_NULL"
    PROP = "$PROP"
    #: The row has an edge to (or from) one named entity: ``[edge type, kind, "out"|"in", "<type>-<uuid>"]``.
    EDGE = "$EDGE"


class ExpressionNode(BaseModel):
    model_config = ConfigDict(from_attributes=True, arbitrary_types_allowed=True)
    # IS_NULL/IS_NOT_NULL are unary: canonical wire shape ``operands=[field]``
    # (a trailing JSON null does not survive axios GET param serialization).
    # ``None`` stays admitted so the legacy ``[field, None]`` form still parses.
    # ``datetime`` is admitted for COLUMN comparisons (``created_date``): the SQLite DateTime
    # type binds only a datetime, so an ISO string would be rejected at execution.
    operands: List[Union["ExpressionNode", StrEnum, str, int, float, bool, datetime, List, None]] = []
    op: Optional[QueryOp] = QueryOp.EQ

    def __init__(self, **data):
        if "operands" not in data:
            if len(data.keys()) == 1:
                object_key = list(data.keys())[0]
                data["operands"] = [object_key, data[object_key]]
            else:
                op_list = [{k: v} for k, v in data.items()]
                data = {"operands": op_list, "op": QueryOp.AND}
        super().__init__(**data)


def any_like(*pairs: "tuple[str, str]") -> ExpressionNode:
    """The match for rows where ANY ``(field, text)`` pair holds — the field contains the text."""
    return ExpressionNode(
        op=QueryOp.OR,
        operands=[ExpressionNode(op=QueryOp.LIKE, operands=[field, f"%{text}%"]) for field, text in pairs],
    )


#: The edge types an ``$EDGE`` test may name. A kind is a plain word ("" = any kind) — each type's kinds
#: are declared where its edges are written, so a new one needs nothing here.
EDGE_TYPES = frozenset({"context", "role"})
_KIND_RE = re.compile(r"^[a-z_]*$")


class EdgeTest(BaseModel):
    """One ``$EDGE`` leaf, checked: the listed row has a ``type`` edge of ``kind`` going ``out`` to
    (or coming ``in`` from) the entity ``other_type``-``other_id``. The other end is always named —
    a test for "any edge" would say whether hidden entities exist."""

    model_config = ConfigDict(frozen=True)
    type: str
    kind: str
    out: bool
    other_type: str
    other_id: str

    @staticmethod
    def of(expr: "ExpressionNode") -> "EdgeTest":
        operands = expr.operands
        if len(operands) != 4 or not all(isinstance(operand, str) for operand in operands):
            raise ValueError("$EDGE takes four strings: edge type, kind, direction, entity")
        from flow_sdk.api.api_types.identifier import is_valid_uuid  # noqa: PLC0415

        edge_type, kind, direction, other = operands
        other_type, _, other_id = other.partition("-")
        named = _FIELD_NAME_RE.match(other_type) and "." not in other_type and is_valid_uuid(other_id)
        if edge_type not in EDGE_TYPES or not _KIND_RE.match(kind) or direction not in ("out", "in") or not named:
            raise ValueError("$EDGE names an unknown edge type, kind, direction or entity")
        return EdgeTest(type=edge_type, kind=kind, out=direction == "out", other_type=other_type, other_id=other_id.lower())

    @staticmethod
    def match(other: Any, *, kind: str = "shared", out: bool = True, type: str = "context") -> "ExpressionNode":  # noqa: A002
        """The ``$EDGE`` leaf for "has a ``type`` edge of ``kind`` to (``out``) / from ``other``"."""
        return ExpressionNode(op=QueryOp.EDGE, operands=[type, kind, "out" if out else "in", str(other)])


def edge_tests(expr: "ExpressionNode | None") -> List[EdgeTest]:
    """Every ``$EDGE`` leaf under ``expr``, checked (raises ``ValueError`` on a malformed one)."""
    if expr is None:
        return []
    if expr.op == QueryOp.EDGE:
        return [EdgeTest.of(expr)]
    return [test for operand in expr.operands if isinstance(operand, ExpressionNode) for test in edge_tests(operand)]


OrderType = Dict[str, Literal["asc", "desc"]]
#: The keys of a filter beside `match` (`QueryFilter.parse`; ``PAGING_KEYS`` on the hub too).
PAGING_KEYS = _FILTER_WORDS = frozenset({"limit", "offset", "after", "order_by", "expand"})
# A plain field name, as on the hub; the desktop also sorts on dotted JSON paths (``input.created``), each
# segment a plain name.
_FIELD_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")


def order_terms(order_by, paged: bool = False) -> list[tuple[str, bool]]:
    """``(field, descending)`` terms for ``order_by`` — the hub's rule: a page with no order is newest first
    (``created_date DESC``), and whenever there is an order the ``id`` settles every tie so equal keys never
    shuffle rows between pages."""
    if isinstance(order_by, (dict, str)):
        order_by = [order_by]
    terms: list[tuple[str, bool]] = []
    for spec in order_by or []:
        if isinstance(spec, str):
            spec = {spec.lstrip("-"): "desc" if spec.startswith("-") else "asc"}
        if isinstance(spec, dict):
            for field, direction in spec.items():
                terms.append((field, str(direction).lower() == "desc"))
    if paged and not terms:
        terms = [("created_date", True)]
    if terms and not any(field == "id" for field, _ in terms):
        terms.append(("id", False))
    return terms


def sort_in_order(rows: list, order_by, paged: bool = False) -> list:
    """``rows`` in the order the database would answer them (``order_terms``): nulls last ascending and
    first descending, as on the hub. For lists a database cannot order — a merge of two reads."""
    for field, descending in reversed(order_terms(order_by, paged)):
        rows.sort(key=lambda r, f=field: (getattr(r, f, None) is None, getattr(r, f, None)), reverse=descending)
    return rows


class QueryFilter(BaseModel):
    model_config = ConfigDict(from_attributes=True, arbitrary_types_allowed=True, extra="forbid")

    type: str | None = None
    match: ExpressionNode | None = None
    order_by: Optional[OrderType | List[OrderType]] = None
    limit: Optional[int] = Field(None, ge=1)
    offset: Optional[int] = Field(None, ge=0)
    #: A page's ``next_cursor``: continue right after that page's last row, in the same order.
    after: Optional[str] = None
    expand: Optional[List[str]] = None
    # Set by a driver's ``get_all``: how many stored rows the page consumed, unreadable ones included, so a
    # caller paging on can count them into its next offset. Not part of the filter's JSON.
    _rows_read: Optional[int] = PrivateAttr(default=None)

    @property
    def rows_read(self) -> Optional[int]:
        return self._rows_read

    @rows_read.setter
    def rows_read(self, value: Optional[int]) -> None:
        self._rows_read = value

    @field_validator("order_by")
    @classmethod
    def _order_by_fields_are_identifiers(cls, value):
        # ORDER BY keys cannot be bound parameters, so a key that is not a plain field name is refused here.
        for spec in value if isinstance(value, list) else [value] if value else []:
            for field in spec:
                if not _FIELD_NAME_RE.match(field):
                    raise ValueError(f"order_by: not a field name: {field!r}")
        return value

    def __init__(self, **data):
        super().__init__(**data)

    def _add_expand(self, expand: str):
        if not self.expand:
            self.expand = []
        if expand not in self.expand:
            self.expand.append(expand)

    def _remove_expand(self, expand: str):
        if self.expand and expand in self.expand:
            self.expand.remove(expand)

    # noinspection PyUnresolvedReferences
    @classmethod
    def available_expansions(cls) -> List[str]:
        return [expansion_type.value for expansion_type in ExpansionType]

    @property
    def expanded_field_names(self) -> List[str]:
        return self.expand or []

    @property
    def expand_auth_scopes(self) -> bool:
        if not self.expand:
            return False
        return ExpansionType.AuthScopes.value in self.expand

    @expand_auth_scopes.setter
    def expand_auth_scopes(self, value: bool):
        if value:
            self._add_expand(ExpansionType.AuthScopes.value)
        else:
            self._remove_expand(ExpansionType.AuthScopes.value)

    @property
    def expand_permissions(self) -> bool:
        if not self.expand:
            return False
        return ExpansionType.Permissions.value in self.expand

    @expand_permissions.setter
    def expand_permissions(self, value: bool):
        if value:
            self._add_expand(ExpansionType.Permissions.value)
        else:
            self._remove_expand(ExpansionType.Permissions.value)

    @property
    def expand_is_private(self) -> bool:
        if not self.expand:
            return False
        return ExpansionType.IsPrivate.value in self.expand

    @expand_is_private.setter
    def expand_is_private(self, value: bool):
        if value:
            self._add_expand(ExpansionType.IsPrivate.value)
        else:
            self._remove_expand(ExpansionType.IsPrivate.value)

    @property
    def expand_blobs(self) -> bool:
        if not self.expand:
            return False
        return ExpansionType.Blobs.value in self.expand

    @expand_blobs.setter
    def expand_blobs(self, value: bool):
        if value:
            self._add_expand(ExpansionType.Blobs.value)
        else:
            self._remove_expand(ExpansionType.Blobs.value)

    @staticmethod
    def by_type(entity_type: str, keyval_match: dict | None = None) -> "QueryFilter":
        if keyval_match:
            return QueryFilter.parse({"match": keyval_match}, entity_type)
        return QueryFilter.parse({}, entity_type)

    @staticmethod
    def parse(filter_json: str | Dict[str, Any], entity_type: str | None = None) -> "QueryFilter":
        try:
            if isinstance(filter_json, str):
                data = json.loads(filter_json)
            else:
                data = filter_json

            # A map without `match` is the match itself (`{"status": "open"}`) -- unless every key is a
            # filter word: `{"limit": 3}` is a page of three, never "the rows whose limit is 3".
            if "match" not in data and not (data and set(data) <= _FILTER_WORDS):
                data = {"match": data}
            e = QueryFilter(**data)
            edge_tests(e.match)  # a malformed $EDGE is refused here, before any query is built
            if entity_type:
                e.type = entity_type.lower()
            return e
        except json.JSONDecodeError as e:
            logging.error(f"JSONDecodeError: {filter_json=} {entity_type=} {traceback.format_exc()}")
            raise ValueError(f"Invalid query filter JSON: {e}")
        except ValidationError as e:
            logging.error(f"ValidationError: {filter_json=} {entity_type=} {traceback.format_exc()}")
            raise ValueError(f"Validation error: {e}")
        except Exception as e:
            logging.error(f"Unexpected error: {filter_json=} {entity_type=} {traceback.format_exc()}")
            raise ValueError(f"An unexpected error occurred: {e}")


def page_order(order_by: Any) -> List[tuple[str, str]]:
    """A paged list's full order as ``[(field, "asc"|"desc")]``: the asked order (newest first when none),
    always ending in the id so no two rows tie (``order_terms`` with ``paged``, the hub's ``page_order``)."""
    return [(field, "desc" if descending else "asc") for field, descending in order_terms(order_by, paged=True)]


def _field_value(row: Dict[str, Any], field: str) -> Any:
    """``row``'s value at ``field``, a dotted path walking nested maps (``input.created``)."""
    value: Any = row
    for segment in field.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(segment)
    return value


def encode_cursor(order: List[tuple[str, str]], row: Dict[str, Any]) -> Optional[str]:
    """``next_cursor`` for a page ending at ``row`` (its wire fields); None when a sort value is missing —
    a null has no place to continue from, so the caller pages by offset."""
    values = [_field_value(row, field) for field, _ in order]
    if any(value is None for value in values):
        return None
    raw = json.dumps({"order": order, "values": values}, separators=(",", ":"), default=str)
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def keyset_after(order: List[tuple[str, str]], cursor: str) -> ExpressionNode:
    """The rows after ``cursor`` in ``order``: (a > x) OR (a = x AND b > y) ..., each term in its direction."""
    try:
        decoded = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        cursor_order = [tuple(term) for term in decoded["order"]]
        values = decoded["values"]
    except Exception as e:  # noqa: BLE001 -- any malformed cursor is the caller's error
        raise ValueError(f"after: not a cursor this server issued ({e})")
    if cursor_order != [tuple(term) for term in order] or not isinstance(values, list) or len(values) != len(order):
        raise ValueError("after: the cursor was issued for a different order_by")
    branches = []
    for i, (field, direction) in enumerate(order):
        step = ExpressionNode(op=QueryOp.LT if direction == "desc" else QueryOp.GT, operands=[field, values[i]])
        ties = [ExpressionNode(op=QueryOp.EQ, operands=[f, values[j]]) for j, (f, _) in enumerate(order[:i])]
        branches.append(ExpressionNode(op=QueryOp.AND, operands=[*ties, step]) if ties else step)
    return branches[0] if len(branches) == 1 else ExpressionNode(op=QueryOp.OR, operands=branches)
