"""The cards of one doc: find them, check them against their kind, write one back."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

import yaml

from flow_sdk.capsules.atomic import capsule_lock
from flow_sdk.lw.blocks import _problem, scan_fences
from flow_sdk.lw.collection import Problem, _read, _write

CARD = "card"
#: The fields every card has, before its kind's own.
HEAD = ("id", "kind")


@dataclass
class Card:
    path: Path
    line: int  # 1-based line of the opening fence
    end_line: int
    id: str = ""
    kind: str = ""
    data: dict = field(default_factory=dict)  # the kind's fields, as written
    problems: list[str] = field(default_factory=list)
    indent: str = ""


def _shape(kind: str, root: Optional[Path]) -> Any:
    """The registered type of ``kind`` (a bare name a schema under ``root`` defines works), or None."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415
    from flow_sdk.schema.data_spec.declared import ensure_shipped, kind_in, load_root  # noqa: PLC0415

    ensure_shipped()
    if root is not None:
        load_root(root)
    shape = SchemaRegistry.kind_type((kind_in(root, kind) if root is not None else None) or kind)
    return shape if isinstance(shape, type) and hasattr(shape, "model_fields") else None


@lru_cache(maxsize=None)
def _adapter(shape: Any) -> Any:
    from pydantic import TypeAdapter  # noqa: PLC0415

    return TypeAdapter(shape)


def check(body: Any, root: Optional[Path] = None) -> tuple[Any, list[str]]:
    """One card body's kind type (None when unknown) and what is wrong with it: its head, then its
    fields against its kind (shape only). An unknown kind is a problem — never read as "anything"."""
    from pydantic import ValidationError  # noqa: PLC0415

    if not isinstance(body, dict):
        return None, ["the card body must be a YAML mapping"]
    problems = [f"{name}: required" for name in HEAD if not isinstance(body.get(name), str) or not body[name]]
    if problems:
        return None, problems
    shape = _shape(body["kind"], root)
    if shape is None:
        return None, [f"kind: no kind '{body['kind']}' is registered"]
    try:
        _adapter(shape).validate_python({k: v for k, v in body.items() if k not in HEAD})
    except ValidationError as exc:
        problems = [_problem(error) for error in exc.errors()]
    return shape, problems


def check_body(body: Any, root: Optional[Path] = None) -> list[str]:
    """What is wrong with one card body (see :func:`check`)."""
    return check(body, root)[1]


def parse_cards(text: str, path: Path, root: Optional[Path] = None) -> list[Card]:
    """Every card of one doc, each checked. Two cards with one id is a problem on the second."""
    cards, seen = [], set()
    for fence in scan_fences(text, (CARD,)):
        card = Card(path, fence.line, fence.end_line, indent=fence.indent)
        try:
            body = yaml.safe_load(fence.body)
        except yaml.YAMLError as exc:
            card.problems = [f"invalid YAML: {str(exc).splitlines()[0]}"]
            cards.append(card)
            continue
        card.problems = check_body(body, root)
        if isinstance(body, dict):
            card.id, card.kind = str(body.get("id") or ""), str(body.get("kind") or "")
            card.data = {k: v for k, v in body.items() if k not in HEAD}
        if card.id and card.id in seen:
            card.problems.append(f"id: '{card.id}' is used by another card in this doc")
        seen.add(card.id)
        cards.append(card)
    return cards


def render_card(card_id: str, kind: str, data: dict) -> str:
    """A card as it is stored, fence included: head first, then the fields in the order given."""
    body = {"id": card_id, "kind": kind, **{k: v for k, v in data.items() if k not in HEAD}}
    dumped = yaml.safe_dump(body, sort_keys=False, allow_unicode=True, default_flow_style=False, width=10000)
    return f"```{CARD}\n{dumped}```"


def _splice(text: str, card: Card, block: list[str]) -> str:
    """``text`` with ``card``'s lines replaced by ``block``; an empty block also takes one of the
    blank lines that were around the card."""
    lines = text.split("\n")
    before, after = lines[:card.line - 1], lines[card.end_line:]
    while not block and before and after and not before[-1].strip() and not after[0].strip():
        after = after[1:]
    return "\n".join(before + block + after)


def put_card(doc: Path, card_id: str, kind: str, data: dict, root: Optional[Path] = None) -> list[Problem]:
    """Write one card into ``doc``: replace the card with ``card_id``, or add it at the end. The rest
    of the file is left as it is, line ends included. Nothing is written when the card has a problem."""
    doc = Path(doc).resolve()
    if not doc.is_file():
        return [Problem(doc, 1, "the doc does not exist; create it first")]
    problems = check_body({"id": card_id, "kind": kind, **data}, root)
    if problems:
        return [Problem(doc, 1, p) for p in problems]
    with capsule_lock(doc):
        text, newline = _read(doc)
        current = next((c for c in parse_cards(text, doc, root) if c.id == card_id), None)
        if current and current.kind and current.kind != kind:
            return [Problem(doc, current.line, f"card '{card_id}' is a {current.kind} here, not {kind}")]
        rendered = render_card(card_id, kind, data)
        if current:
            text = _splice(text, current, [current.indent + line for line in rendered.split("\n")])
        else:
            text = text.rstrip("\n") + "\n\n" + rendered + "\n"
        _write(doc, text, newline)
    return []


def drop_card(doc: Path, card_id: str) -> list[Problem]:
    """Delete the card with ``card_id`` from ``doc``, with one of the blank lines around it."""
    doc = Path(doc).resolve()
    if not doc.is_file():
        return [Problem(doc, 1, "the doc does not exist")]
    with capsule_lock(doc):
        text, newline = _read(doc)
        current = next((c for c in parse_cards(text, doc) if c.id == card_id), None)
        if current is None:
            return [Problem(doc, 1, f"no card has the id '{card_id}' in this doc")]
        _write(doc, _splice(text, current, []), newline)
    return []
