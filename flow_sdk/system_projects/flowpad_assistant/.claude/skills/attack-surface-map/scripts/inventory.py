#!/usr/bin/env python3
"""Entry-point inventory for a Python service: every decorated handler that answers a caller.

Static (AST) only: nothing is imported or run. Finds functions whose decorator is a route or a
registry call -- FastAPI/Starlette/Flask style (`router.get`, `app.websocket`, `api_route`, ...)
plus any project decorator named with --decorator (e.g. `action`, `action.post`).

  inventory.py --root <repo> [--include 'pkg/**/*.py' ...] [--exclude '*/tests/*' ...]
               [--decorator action --decorator register_action ...] [--name-keyword action_name]
               [--doc docs/security/map.md ...]          # mark which entries a doc names
               [--base <commit>]                         # mark entries added / changed since a commit
               [--json out.json]

Text output, one line per entry:  <flags> <file>:<line> <kind> <name> <decorator>
flags: `!` not named in any --doc, `+` added since --base, `~` handler body changed since --base.
The doc match is by text (the entry's path, name or function name), so it is a lead, never proof
that the doc covers it.
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

HTTP_VERBS = {"get", "post", "put", "patch", "delete", "head", "options"}
ROUTE_VERBS = HTTP_VERBS | {"api_route", "route", "websocket", "websocket_route", "add_api_route", "add_route"}
DEFAULT_EXCLUDE = ["*/tests/*", "*/test_*.py", "*/node_modules/*", "*/.venv/*"]
NAME_KEYWORDS = ["name"]  # decorator keywords that carry a registry entry's name; extend with --name-keyword


@dataclass
class Entry:
    file: str
    line: int
    end_line: int
    kind: str  # route | websocket | registry
    name: str  # the path or action name it answers
    function: str
    decorator: str
    methods: list[str] = field(default_factory=list)
    options: dict = field(default_factory=dict)  # constant keyword arguments on the decorator (public, ...)
    in_doc: bool | None = None
    added: bool = False
    changed: bool = False


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False).stdout


def _files(root: Path, include: list[str], exclude: list[str]) -> list[Path]:
    listed = _git(root, "ls-files", "*.py").split() or [str(p.relative_to(root)) for p in root.rglob("*.py")]
    out = []
    for rel in listed:
        if include and not any(fnmatch.fnmatch(rel, g) for g in include):
            continue
        if any(fnmatch.fnmatch("/" + rel, g) or fnmatch.fnmatch(rel, g) for g in exclude):
            continue
        out.append(root / rel)
    return sorted(out)


def _strings(node: ast.AST) -> list[str]:
    return [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def _keywords(call: ast.Call) -> dict:
    flags = {}
    for kw in call.keywords:
        if kw.arg and isinstance(kw.value, ast.Constant):
            flags[kw.arg] = kw.value.value
        elif kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple)):
            flags[kw.arg] = [s.upper() for s in _strings(kw.value)]
    return flags


def _classify(func: ast.AST, call: ast.Call | None, fn: ast.AST, registries: set[str]) -> Entry | None:
    dotted = ast.unparse(func)
    parts = dotted.split(".")
    verb = parts[-1]
    is_registry = bool(registries & {dotted, parts[0], verb})
    if verb not in ROUTE_VERBS and not is_registry:
        return None
    # A path built at runtime (an f-string, a constant) is kept as its source text, never dropped.
    args = [a.value if isinstance(a, ast.Constant) and isinstance(a.value, str) else ast.unparse(a)
            for a in (call.args[:1] if call else [])]
    flags = _keywords(call) if call else {}
    methods = [verb.upper()] if verb in HTTP_VERBS else flags.get("methods") or []
    if is_registry and verb not in ROUTE_VERBS - HTTP_VERBS:
        kind = "registry"
        name = next((flags[k] for k in NAME_KEYWORDS if flags.get(k)), None) or (args[0] if args else fn.name)
    else:
        kind = "websocket" if verb.startswith("websocket") else "route"
        name = args[0] if args else flags.get("path", "")
    return Entry("", fn.lineno, getattr(fn, "end_lineno", fn.lineno), kind, str(name), fn.name,
                 ast.unparse(call or func)[:200], list(methods), {k: v for k, v in flags.items() if k != "methods"})


def scan(path: Path, root: Path, registries: set[str]) -> list[Entry]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError):
        return []
    found = _scan_tree(tree, registries)
    for entry in found:
        entry.file = str(path.relative_to(root))
    return found


def _scan_tree(tree: ast.AST, registries: set[str]) -> list[Entry]:
    found = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in fn.decorator_list:
            call = dec if isinstance(dec, ast.Call) else None
            func = call.func if call else dec
            entry = _classify(func, call, fn, registries) if isinstance(func, (ast.Attribute, ast.Name)) else None
            if entry:
                found.append(entry)
    return found


def _changed_ranges(root: Path, base: str) -> tuple[set[str], dict[str, list[tuple[int, int]]]]:
    added_files = set(_git(root, "diff", "--name-only", "--diff-filter=A", f"{base}..HEAD").split())
    ranges: dict[str, list[tuple[int, int]]] = {}
    current = None
    for line in _git(root, "diff", "-U0", f"{base}..HEAD", "--", "*.py").splitlines():
        if line.startswith("+++ "):
            current = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("@@") and current:
            m = re.search(r"\+(\d+)(?:,(\d+))?", line)
            if m:
                start, count = int(m.group(1)), int(m.group(2) or 1)
                ranges.setdefault(current, []).append((start, start + max(count, 1) - 1))
    return added_files, ranges


def _old_handlers(root: Path, base: str, file: str, registries: set[str]) -> set[tuple[str, str]]:
    """(function, name) of every handler the file had at `base`: one git show per file, parsed once."""
    old = _git(root, "show", f"{base}:{file}")
    try:
        tree = ast.parse(old) if old else None
    except SyntaxError:
        return set()
    return {(e.function, e.name) for e in _scan_tree(tree, registries)} if tree else set()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=".")
    ap.add_argument("--include", action="append", default=[])
    ap.add_argument("--exclude", action="append", help=f"default: {DEFAULT_EXCLUDE}")
    ap.add_argument("--name-keyword", action="append", default=[],
                    help="decorator keyword holding a registry entry's name, e.g. action_name")
    ap.add_argument("--decorator", action="append", default=[], help="project registry decorator, e.g. action")
    ap.add_argument("--doc", action="append", default=[])
    ap.add_argument("--base")
    ap.add_argument("--json")
    a = ap.parse_args()

    root = Path(a.root).resolve()
    NAME_KEYWORDS[:0] = a.name_keyword
    entries = [e for f in _files(root, a.include, a.exclude or DEFAULT_EXCLUDE)
               for e in scan(f, root, set(a.decorator))]

    if a.doc:
        corpus = "\n".join(Path(root, d).read_text(encoding="utf-8", errors="ignore") for d in a.doc).lower()
        for e in entries:
            keys = {e.name.strip("/").lower(), e.function.lower(), e.name.strip("/").lower().replace("_", "-")}
            e.in_doc = any(len(k) > 4 and k in corpus for k in keys)

    if a.base:
        added_files, ranges = _changed_ranges(root, a.base)
        old: dict[str, set[tuple[str, str]]] = {}
        for e in entries:
            if e.file not in ranges:  # untouched since base: neither added nor changed
                continue
            if e.file in added_files:
                e.added = True
                continue
            if e.file not in old:
                old[e.file] = _old_handlers(root, a.base, e.file, set(a.decorator))
            if (e.function, e.name) not in old[e.file]:
                e.added = True
            elif any(s <= e.end_line and t >= e.line for s, t in ranges[e.file]):
                e.changed = True

    for e in sorted(entries, key=lambda x: (x.file, x.line)):
        mark = ("!" if e.in_doc is False else " ") + ("+" if e.added else "~" if e.changed else " ")
        meth = ",".join(e.methods) or "*"
        print(f"{mark} {e.file}:{e.line} {e.kind} {meth} {e.name} [{e.function}] {e.decorator}")  # noqa: T201
    n = len(entries)
    print(f"# {n} entries; not in doc: {sum(e.in_doc is False for e in entries)}; "  # noqa: T201
          f"added: {sum(e.added for e in entries)}; changed: {sum(e.changed for e in entries)}", file=sys.stderr)
    if a.json:
        Path(a.json).write_text(json.dumps([asdict(e) for e in entries], indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
