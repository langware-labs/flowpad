#!/usr/bin/env python3
"""fetch_item.py — the deterministic writer behind `docit fetch`.

The agent gathers one item (a conversation, a chart, a page, a mock) and hands
it here as JSON; this script places it under ``<root>/<scenario>/<channel>/``,
copies the originals next to it and renders ``item.md`` from the template. The
agent never writes ``item.md`` by hand, so every item reads the same way.

Usage:
    fetch_item.py --scenario <name> [--root notes] [--item item.json]   # JSON on stdin if no --item
    fetch_item.py --scenario <name> [--root notes] --brief brief.json    # the scenario's <scenario>.md

Item JSON: ``title, channel, provider, ref, permalink?, participants?, occurred?,
messages? [{at, author, body, files?}], content?, files? [{path, what?}]``.
Brief JSON: ``title, purpose, sources?``.

Prints the item folder (or brief path) it wrote.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal


def _load_env() -> None:
    """Same instance resolution as ``docs_index_report.py`` — before importing flow_sdk."""
    if os.environ.get("FLOWPAD_SKIP_DOTENV", "").lower() == "true":
        return
    try:
        from dotenv import find_dotenv, load_dotenv
    except ImportError:
        return
    env_file = find_dotenv(os.getenv("ENV", ".env.local"))
    if env_file:
        load_dotenv(env_file, override=True)


_load_env()

from flow_sdk.llm_index.markdown_document import parse_frontmatter, render_frontmatter  # noqa: E402
from flow_sdk.schema.data_spec.frontmatter import FrontMatter  # noqa: E402
from flow_sdk.schema.data_spec.spec import DataSpec  # noqa: E402

ITEM_FILE = "item.md"
Channel = Literal["email", "slack", "whatsapp", "telegram", "linkedin", "chart", "html", "mock", "file"]
NEVER_COPY = {"CHART.md"}      # an asset marker: copied, it would register a second chart


class FetchedFile(DataSpec):
    path: str
    what: str = ""


class FetchedMessage(DataSpec):
    at: str = ""
    author: str = ""
    body: str = ""
    files: list[str] = []


class FetchInput(DataSpec):
    """What the agent hands over for one item."""

    title: str
    channel: Channel
    provider: str
    ref: str
    permalink: str = ""
    participants: list[str] = []
    occurred: str = ""
    messages: list[FetchedMessage] = []
    content: str = ""
    files: list[FetchedFile] = []


class FetchedItem(FrontMatter):
    """The ``item.md`` header. Flat keys: the docs walk's frontmatter reader is YAML-ish."""


    title: str
    channel: Channel
    source_provider: str
    source_ref: str
    source_permalink: str = ""
    participants: list[str] = []
    occurred: str = ""
    fetched_at: str = ""

    @classmethod
    def of(cls, item: "FetchInput") -> "FetchedItem":
        return cls(
            title=item.title, channel=item.channel, source_provider=item.provider,
            source_ref=item.ref, source_permalink=item.permalink, participants=item.participants,
            occurred=item.occurred, fetched_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        )


class ScenarioBrief(DataSpec):
    title: str
    purpose: str
    sources: list[str] = []


# ── placement ────────────────────────────────────────────────────────────────


def _read_header(md: Path) -> dict:
    return parse_frontmatter(md.read_text(encoding="utf-8", errors="replace"))[0]


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:50] or "item"


def _date_of(item: FetchInput) -> str:
    for candidate in [m.at for m in item.messages] + [item.occurred]:
        if re.match(r"\d{4}-\d{2}-\d{2}", candidate or ""):
            return candidate[:10]
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def find_or_place(channel_dir: Path, item: FetchInput) -> Path:
    """The existing folder of this source item (looked up by provider + ref), else a new one."""
    if channel_dir.is_dir():
        for md in sorted(channel_dir.glob(f"*/{ITEM_FILE}")):
            h = _read_header(md)
            if h.get("source_provider") == item.provider and str(h.get("source_ref")) == item.ref:
                return md.parent
    base = f"{_date_of(item)}-{_slug(item.title)}"
    folder, n = channel_dir / base, 2
    while folder.exists():
        folder, n = channel_dir / f"{base}-{n}", n + 1
    return folder


# ── copying ──────────────────────────────────────────────────────────────────


def _strip_id(md: Path) -> None:
    text = md.read_text(encoding="utf-8", errors="replace")
    if text.startswith("---\n") and (end := text.find("\n---", 4)) > 0:
        head = "\n".join(l for l in text[4:end].splitlines() if not l.startswith("id:"))
        stripped = f"---\n{head}{text[end:]}"
        if stripped != text:
            md.write_text(stripped, encoding="utf-8")


def _file_sha(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def size_and_sha(path: Path) -> tuple[int, str]:
    """One walk: total bytes and a content hash (a folder hashes its relative paths + file hashes)."""
    if path.is_file():
        return path.stat().st_size, _file_sha(path)
    size, h = 0, hashlib.sha256()
    for f in sorted(p for p in path.rglob("*") if p.is_file()):
        size += f.stat().st_size
        h.update(f.relative_to(path).as_posix().encode() + b"\0" + _file_sha(f).encode() + b"\n")
    return size, h.hexdigest()


def copy_in(src: Path, folder: Path) -> Path | None:
    """Copy one original into the item folder; the copy never looks like an asset."""
    if src.name in NEVER_COPY:
        return None
    dest = folder / src.name
    if src.is_dir():
        shutil.copytree(src, dest, dirs_exist_ok=True, ignore=shutil.ignore_patterns(*NEVER_COPY))
    else:
        shutil.copy2(src, dest)
    for md in dest.rglob("*.md") if dest.is_dir() else [dest] if dest.suffix.lower() == ".md" else []:
        _strip_id(md)
    return dest


def stub_raw_folders(folder: Path) -> None:
    """A folder with no markdown would get an LLM-built index; mark it hand-kept instead."""
    for dirpath, _, names in os.walk(folder):
        sub = Path(dirpath)
        if sub != folder and not any(n.endswith(".md") for n in names):
            (sub / "index.md").write_text(
                "---\nmanual: true\n---\n\n# " + sub.name + "\n\nRaw files of a fetched item: "
                + ", ".join(sorted(names)) + "\n",
                encoding="utf-8",
            )


# ── rendering ────────────────────────────────────────────────────────────────


def render(item: FetchInput, files: list[tuple[Path, str]]) -> str:
    line = [f"**Channel:** {item.channel}"]
    if item.participants:
        line.append("**Participants:** " + ", ".join(item.participants))
    if item.occurred:
        line.append(f"**When:** {item.occurred}")
    if item.permalink:
        line.append(f"[open original]({item.permalink})")
    out = [render_frontmatter(FetchedItem.of(item).model_dump()), f"# {item.title}", " · ".join(line)]

    if item.messages:
        out.append("## Conversation")
        for m in item.messages:
            block = [f"### {m.at} — {m.author}".strip(), m.body.strip()]
            block += [f"📎 [{Path(f).name}]({Path(f).name})" for f in m.files]
            out.append("\n\n".join(b for b in block if b))
    else:
        out += ["## Content", item.content.strip() or "_(no text content)_"]

    out.append("## Files")
    if files:
        rows = ["| File | What | Size | sha256 |", "| --- | --- | --- | --- |"]
        for p, what in files:
            size, sha = size_and_sha(p)
            rows.append(f"| [{p.name}]({p.name}) | {what} | {size} | `{sha[:12]}` |")
        out.append("\n".join(rows))
    else:
        out.append("_(none)_")
    return "\n\n".join(out) + "\n"


def write_item(root: Path, scenario: str, item: FetchInput) -> Path:
    folder = find_or_place(root / scenario / item.channel, item)
    folder.mkdir(parents=True, exist_ok=True)
    wanted = [(Path(f.path), f.what) for f in item.files]
    for i, m in enumerate(item.messages, 1):
        wanted += [(Path(f), f"attachment of message {i}") for f in m.files]
    copied: list[tuple[Path, str]] = []
    for src, what in wanted:
        if not src.exists():
            raise FileNotFoundError(f"original not found: {src}")
        dest = copy_in(src, folder)
        if dest is not None:
            copied.append((dest, what))
    stub_raw_folders(folder)
    (folder / ITEM_FILE).write_text(render(item, copied), encoding="utf-8")
    return folder


def write_brief(root: Path, scenario: str, brief: ScenarioBrief) -> Path:
    path = root / scenario / f"{scenario}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = [f"# {brief.title}", "## Purpose", brief.purpose.strip()]
    if brief.sources:
        body += ["## Sources", "\n".join(f"- {s}" for s in brief.sources)]
    path.write_text("\n\n".join(body) + "\n", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="fetch_item.py")
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--root", default="notes")
    ap.add_argument("--item", help="item JSON file (default: stdin)")
    ap.add_argument("--brief", help="scenario brief JSON file")
    args = ap.parse_args(argv)
    scenario = _slug(args.scenario)
    root = Path(args.root).resolve()
    if args.brief:
        print(write_brief(root, scenario, ScenarioBrief.model_validate_json(Path(args.brief).read_text())))
        return 0
    raw = Path(args.item).read_text() if args.item else sys.stdin.read()
    print(write_item(root, scenario, FetchInput.model_validate_json(raw)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
