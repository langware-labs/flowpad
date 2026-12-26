"""The tags in a file's text, changed in place: only the names change, every other byte stays.

A doc carries tags in its header (``tag``, ``tags``, ``depends_on``), in its statement blocks (``tag``,
``depends_on``) and as ``[[mentions]]``; a source file in its ``tag`` notes. Pure: text in, text out.
"""

from __future__ import annotations

import re
from typing import Callable, Collection

from flow_sdk.lw.blocks import scan_fences
from flow_sdk.schema.data_spec.lw_spec import BLOCK_KINDS
from flow_sdk.tags.grammar import to_tag
from flow_sdk.wiki.parser import rewrite_wikilinks

#: One tag in, the tag to write out. The same one back leaves the text alone.
Change = Callable[[str], str]

_KEY = re.compile(r"^(\s*)(?:tag|tags|depends_on)\s*:")
_ITEM = re.compile(r"^\s*-\s+")
#: One value of a YAML list: what stands between commas, brackets and quotes.
_VALUE = re.compile(r"[^\[\],'\"\r\n]+")
_NOTE = "flowpad:capsule tag"
_NOTE_KEY = re.compile(r"^(\S+)(\s+)(['\"]?)([^'\":\s]+)\3(\s*:.*)$", re.S)


def _values(text: str, change: Change) -> str:
    """Every tag of one YAML value (``a.b``, ``"a.b"``, ``[a, b]``). A comment after it is not a value."""

    def one(found: re.Match) -> str:
        written = found.group().strip()
        tag = to_tag(written)
        changed = change(tag) if tag else tag
        return found.group() if changed == tag else found.group().replace(written, changed)

    cut = re.search(r"\s#", text)
    end = cut.start() if cut else len(text)
    return _VALUE.sub(one, text[:end]) + text[end:]


def _mapping(lines: list[str], change: Change) -> list[str]:
    """The tag keys of one YAML mapping: the value on the key's line, or the list under it."""
    first = next((line for line in lines if line.strip()), "")
    own = first[: len(first) - len(first.lstrip())]
    out, listed, bracket = [], False, False  # in the ``- item`` list of a tag key; in its ``[`` list over several lines
    for line in lines:
        start = None
        if bracket:
            start = 0
        elif listed and _ITEM.match(line) and len(line) - len(line.lstrip()) >= len(own):
            start = _ITEM.match(line).end()
        elif (key := _KEY.match(line)) and key.group(1) == own:
            start, listed = key.end(), True
        else:
            listed = False
        if start is not None:
            bracket = (bracket or "[" in line[start:]) and "]" not in line[start:]
            line = line[:start] + _values(line[start:], change)
        out.append(line)
    return out


def rewrite_doc(text: str, change: Change, *, pages: Collection[str] = ()) -> str:
    """``text`` with every tag of a doc through ``change``. A mention in ``pages`` leads to a page of that
    name, not to the tag, so it stays."""
    lines = text.split("\n")
    if lines[0].strip() == "---":
        end = next((i for i, line in enumerate(lines) if i and line.strip() == "---"), 1)
        lines[1:end] = _mapping(lines[1:end], change)
    for fence in scan_fences(text, BLOCK_KINDS):
        lines[fence.line : fence.end_line - 1] = _mapping(lines[fence.line : fence.end_line - 1], change)
    return rewrite_wikilinks("\n".join(lines), lambda word: word if word in pages else change(word))


def rewrite_notes(text: str, change: Change) -> str:
    """``text`` with the tags of its ``flowpad:capsule tag`` notes through ``change``: the keys under ``tags:``."""
    out, inside, own = [], False, None  # own: the indent of the keys under ``tags:``; 0 until the first one is read
    for line in text.split("\n"):
        if _NOTE in line or "flowpad:endcapsule" in line:
            inside, own = _NOTE in line, None
        elif inside and (entry := _NOTE_KEY.match(line)):
            leader, indent, quote, name, rest = entry.groups()
            if own is None:
                own = 0 if name == "tags" else None
            elif len(indent) == (own := own or len(indent)):  # deeper = the text of the entry above
                line = f"{leader}{indent}{quote}{change(name)}{quote}{rest}"
        out.append(line)
    return "\n".join(out)
