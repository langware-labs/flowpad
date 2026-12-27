"""A project's lw: every statement doc under its docs, checked and walked as one dependency tree.

Tags are the one tag system's. A block's tag is also listed in its doc's frontmatter ``tags`` (``put``
keeps it there), which is what binds the doc to the tag in the tag index — so ``flow tag get`` and the
tag graph find statement docs with no index of their own. A dependency names a block's tag or a doc's
tag; another project's tag carries its ``--<ns>--`` prefix and is looked up in that project's lw.
``flow.json`` says where that project is (:meth:`Collection.package`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any, Iterable, Iterator, NamedTuple, Optional

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.assets.document import DocumentConflict, content_revision
from flow_sdk.assets.frontmatter import _extract_frontmatter, _yaml_load, merge_frontmatter
from flow_sdk.assets.project_manifest import namespace_for, project_root_of
from flow_sdk.capsules.atomic import atomic_write, capsule_lock
from flow_sdk.capsules.errors import CapsuleError
from flow_sdk.fs_store.indexer.walk import gitignore_walk
from flow_sdk.fs_store.operations.namespace_roots import root_for
from flow_sdk.lw.blocks import Block, parse_blocks, render_block, validate
from flow_sdk.schema.data_spec.lw_spec import BLOCK_KINDS, TagStatementsSpec
from flow_sdk.tags.grammar import namespace_from_name, split_namespace


@dataclass
class Problem:
    path: Path
    line: int
    message: str

    def __str__(self) -> str:
        return f"{short(self.path)}:{self.line}: {self.message}"


@dataclass
class Collection:
    root: Path
    blocks: list[Block] = field(default_factory=list)
    doc_tags: dict[str, Path] = field(default_factory=dict)  # a frontmatter tag -> its doc
    own_tags: dict[str, Path] = field(default_factory=dict)  # a frontmatter ``tag``, the doc's own -> its doc
    doc_deps: dict[Path, list[str]] = field(default_factory=dict)  # a doc holding blocks -> its ``depends_on``
    #: Other projects' docs roots by namespace, for ``--<ns>--`` dependencies the machine cannot place itself.
    packages: dict[str, Path] = field(default_factory=dict)
    _by_tag: Optional[dict[str, Block]] = field(default=None, repr=False)
    _foreign: dict[str, Optional["Collection"]] = field(default_factory=dict, repr=False)
    #: A ``flow.json`` entry, by position -> its folder here and that folder's namespace.
    _placed: dict[int, tuple[Optional[Path], Optional[str]]] = field(default_factory=dict, repr=False)

    def by_tag(self) -> dict[str, Block]:
        """The valid blocks by tag. Built once: a collection is read after it is loaded."""
        if self._by_tag is None:
            self._by_tag = {b.tag: b for b in self.blocks if b.tag}
        return self._by_tag

    def has(self, tag: str) -> bool:
        return tag in self.doc_tags or tag in self.by_tag()

    def package(self, ns: str) -> Optional["Collection"]:
        """Project ``ns``'s own lw (this one, for its own namespace), or None when it is not on this
        computer. It is where the caller said, else where this project's ``flow.json`` says, else where
        a running Flowpad knows it. Looked up on the first ask only: finding a git checkout takes a second."""
        if ns == self._namespace:
            return self
        if ns not in self._foreign:
            where = self.packages.get(ns) or self._declared_folder(ns) or root_for(ns)
            self._foreign[ns] = load(_docs_in(where)) if where else None
        return self._foreign[ns]

    def declares(self, ns: str) -> bool:
        """This project's ``flow.json`` has an entry named after ``ns``. The name is all there is to go by
        when the project is not here: its namespace is written in its own manifest."""
        return any(namespace_from_name(dep.name) == ns for dep in self._declared)

    @cached_property
    def _namespace(self) -> Optional[str]:
        return namespace_for(self.root)

    @cached_property
    def _declared(self) -> list:
        from flow_sdk.assets import flow_json  # noqa: PLC0415

        return flow_json.read(project_root_of(self.root)).entries()

    def _declared_folder(self, ns: str) -> Optional[Path]:
        from flow_sdk.builtin.project_dependencies import local_folder  # noqa: PLC0415

        # The entry named after the namespace first: it is nearly always the one.
        for i, dep in sorted(enumerate(self._declared), key=lambda e: namespace_from_name(e[1].name) != ns):
            if i not in self._placed:
                folder = local_folder(dep, project_root_of(self.root))
                self._placed[i] = (folder, namespace_for(folder) if folder else None)
            folder, claimed = self._placed[i]
            if folder and claimed == ns:
                return folder
        return None


def short(path: Path) -> str:
    """The path as typed from the working directory, when it is under it."""
    try:
        return str(path.resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        return str(path)


def _docs_in(project: Path) -> Path:
    """Where a known project's statement docs sit: its ``docs`` subfolder, else the folder itself."""
    project = Path(project).resolve()
    return project / "docs" if (project / "docs").is_dir() else project


def docs_root(start: Path) -> Path:
    """Where a project's statement docs are looked for: its ``docs`` folder, else the project itself."""
    return _docs_in(project_root_of(start) or start)


def _tag_list(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    return [v for v in value if isinstance(v, str) and v] if isinstance(value, list) else []


def _front(text: str) -> dict[str, Any]:
    raw = _extract_frontmatter(text)
    return _yaml_load(raw) if raw else {}


def _docs(root: Path) -> list[Path]:
    """The markdown files under ``root`` — what the indexer would see: ignored folders
    (``node_modules``, dot folders, anything ``.gitignore`` names) and symlinks are left out."""
    return [path.resolve() for _dir, _subdirs, files in gitignore_walk(root) for path in files if path.suffix.casefold() == ".md"]


def load(
    root: Path, overrides: Optional[dict[Path, str]] = None, packages: Optional[dict[str, Path]] = None,
    containing: str = "",
) -> Collection:
    """Read every doc under ``root``. ``overrides`` stands in for file contents not written yet. ``containing``
    parses only the docs with that text in them: enough to find one tag, not to check anything."""
    overrides = {p.resolve(): t for p, t in (overrides or {}).items()}
    collection = Collection(Path(root).resolve(), packages=dict(packages or {}))
    for path in sorted(set(_docs(collection.root)) | set(overrides)):
        # A doc that is not valid UTF-8 is still a doc: its readable part is read, never a crash.
        text = overrides[path] if path in overrides else path.read_text(encoding="utf-8", errors="replace")
        if containing not in text:
            continue
        front = _front(text)
        # ``tag`` is the doc's own tag; ``tags`` is every tag the index binds the doc to.
        for tag in _tag_list(front.get("tag")) + _tag_list(front.get("tags")):
            collection.doc_tags.setdefault(tag, path)
        for tag in _tag_list(front.get("tag")):
            collection.own_tags.setdefault(tag, path)
        found = parse_blocks(text, path) if any(kind in text for kind in BLOCK_KINDS) else []
        if found:
            collection.blocks += found
            collection.doc_deps[path] = _tag_list(front.get("depends_on"))
    return collection


def _links(collection: Collection) -> Iterator[tuple[Path, int, str]]:
    """Every dependency in the collection, with where it is written."""
    for block in collection.blocks:
        for dep in block.depends_on:
            yield block.path, block.line, dep
    for path, deps in collection.doc_deps.items():
        for dep in deps:
            yield path, 1, dep


def _check_links(collection: Collection, only: Optional[Path] = None) -> tuple[list[Problem], list[Problem]]:
    """The dependencies that name nothing, and those that could not be looked at. ``only`` one doc's."""
    problems: list[Problem] = []
    notes: list[Problem] = []
    for path, line, dep in _links(collection):
        if only and path != only:
            continue
        ns, bare = split_namespace(dep)
        target = collection.package(ns) if ns else collection
        if target is None and collection.declares(ns):
            # Declared but not here (CI, a teammate): not a mistake in the doc.
            notes.append(Problem(path, line, f"depends_on '{dep}': not checked, the package '{ns}' is not on this computer"))
        elif target is None:
            problems.append(Problem(path, line, f"depends_on '{dep}': the package '{ns}' is not known here; add it to flow.json"))
        elif not target.has(bare):
            why = "no block or doc has this tag" if target is collection else f"the package '{ns}' has no block or doc with this tag"
            problems.append(Problem(path, line, f"depends_on '{dep}': {why}"))
    return problems, notes


def unchecked(collection: Collection) -> list[Problem]:
    """The dependencies ``check`` could not look at. Not problems, so the check passes; said, so nobody
    reads it as "verified"."""
    return _check_links(collection)[1]


def check(collection: Collection, only: Optional[Path] = None) -> list[Problem]:
    """Every problem in the collection: each block on its own, then the links between them. ``only``
    looks up just that doc's dependencies: finding another project may take a second."""
    out = [Problem(b.path, b.line, p) for b in collection.blocks for p in b.problems]
    by_tag: dict[str, Block] = {}
    for block in collection.blocks:
        if not block.tag:
            continue
        if block.tag in by_tag:
            first = by_tag[block.tag]
            out.append(Problem(block.path, block.line, f"tag '{block.tag}' is already used at {short(first.path)}:{first.line}"))
        else:
            by_tag[block.tag] = block
    out += _check_links(collection, only)[0]
    edges = {tag: [d for d in block.depends_on if d in by_tag] for tag, block in by_tag.items()}
    for cycle in _cycles(edges):
        block = by_tag[cycle[0]]
        out.append(Problem(block.path, block.line, "dependency cycle: " + " -> ".join(cycle + [cycle[0]])))
    return out


def _cycles(edges: dict[str, list[str]]) -> list[list[str]]:
    """One entry per cycle, each starting at its smallest tag so a cycle is reported once.
    Iterative: a dependency chain may be deeper than the interpreter's call stack."""
    found, state = [], {}
    for start in sorted(edges):
        if start in state:
            continue
        state[start] = 1
        trail, stack = [start], [iter(edges.get(start, []))]
        while stack:
            nxt = next(stack[-1], None)
            if nxt is None:
                state[trail.pop()] = 2
                stack.pop()
            elif state.get(nxt) == 1:
                cycle = trail[trail.index(nxt):]
                pivot = cycle.index(min(cycle))
                found.append(cycle[pivot:] + cycle[:pivot])
            elif nxt not in state:
                state[nxt] = 1
                trail.append(nxt)
                stack.append(iter(edges.get(nxt, [])))
    return found


def related(collection: Collection, tag: str, dependents: bool = False) -> list[Block]:
    """The block for ``tag``, then every block it depends on, nearest first; with ``dependents``,
    every block that depends on it instead."""
    by_tag = collection.by_tag()
    if tag not in by_tag:
        return []
    seen, queue = [tag], [tag]
    while queue:
        node = queue.pop(0)
        nxt = [t for t, b in by_tag.items() if node in b.depends_on] if dependents else by_tag[node].depends_on
        for other in nxt:
            if other in by_tag and other not in seen:
                seen.append(other)
                queue.append(other)
    return [by_tag[t] for t in seen]


def tree(collection: Collection, tag: str) -> list[tuple[int, str, Optional[Block], bool]]:
    """The dependency tree under ``tag`` as ``(depth, tag, block, repeated)`` rows, the way a package
    manager lists it: a shared dependency appears under each thing that uses it, but its own
    dependencies are listed only the first time (``repeated`` marks the later ones). A doc's own tag
    lists the doc's blocks; another package's tag is a leaf."""
    by_tag = collection.by_tag()
    if not collection.has(tag):
        return []

    def children(name: str) -> list[str]:
        block = by_tag.get(name)
        if block is None and name in collection.doc_tags:
            # A doc's own tag: the blocks the doc holds, then what the doc itself depends on.
            doc = collection.doc_tags[name]
            return [b.tag for b in collection.blocks if b.path == doc and b.tag] + collection.doc_deps.get(doc, [])
        return block.depends_on if block else []

    rows: list[tuple[int, str, Optional[Block], bool]] = []
    expanded: set[str] = set()
    stack = [(0, tag)]
    while stack:
        depth, name = stack.pop()
        repeated = name in expanded
        rows.append((depth, name, by_tag.get(name), repeated and bool(children(name))))
        if not repeated:
            expanded.add(name)
            stack.extend((depth + 1, child) for child in reversed(children(name)))
    return rows


def _read(doc: Path) -> tuple[str, str]:
    """The doc's text with ``\\n`` line ends, and the line end the file really uses."""
    raw = doc.read_bytes().decode("utf-8")
    newline = "\r\n" if "\r\n" in raw else "\n"
    return raw.replace("\r\n", "\n"), newline


def _write(doc: Path, text: str, newline: str, written: Optional[list[bytes]] = None) -> None:
    data = text.replace("\n", newline).encode("utf-8")
    atomic_write(doc, data)
    if written is not None:
        written.append(data)


def _stated_apart(items: Iterable[Any], others: Iterable[Any]) -> list[str]:
    """The sentences ``items`` calls ``stated`` and ``others`` does not hold as ``stated``."""
    held = {s.text for s in others if s.basis == "stated"}
    return [s.text for s in items if s.basis == "stated" and s.text not in held]


def _stated_moved(doc: Path, line: int, old: Iterable[Any], new: Iterable[Any]) -> list[Problem]:
    """What ``new`` does to a ``stated`` statement that only its owner does, by hand, in the app: reword, drop or
    downgrade one of ``old``, or mark one ``stated``."""
    lost = [f'stated, so only its owner changes it, in the app: "{text}"' for text in _stated_apart(old, new)]
    made = [f'only its owner marks a statement stated, in the app; leave "basis" out: "{text}"' for text in _stated_apart(new, old)]
    return [Problem(doc, line, message) for message in lost or made]


def _with_basis(spec: Any, old: Iterable[Any]) -> Any:
    """``spec`` with every basis filled in: one left out stays as ``old`` has it, else it is the block's ``new_basis``."""
    had = {s.text: s.basis for s in old}
    statements = [s if s.basis else s.model_copy(update={"basis": had.get(s.text, spec.new_basis)}) for s in spec.statements]
    return spec.model_copy(update={"statements": statements})


def put(
    doc: Path, kind: str, tag: str, body: dict, root: Optional[Path] = None, removed: Optional[list] = None,
    *, starting_text: Optional[str] = None, expected_revision: Optional[str] = None,
    written: Optional[list[bytes]] = None,
) -> list[Problem]:
    """Write one block into ``doc``: replace the block carrying ``tag``, or add it at the end, and
    list the tag in the doc's frontmatter ``tags``. The rest of the file is left as it is, line ends
    included. Nothing is written when the result has a problem in this doc; the problems are returned
    instead. A ``stated`` statement is never changed, lost or made here (:func:`_stated_moved`). Two writers of
    one doc take turns. ``removed`` collects each exception the block held and
    the new one does not, as ``(statement, exception)``: the owner granted it, so losing it is said.

    With ``starting_text`` a missing doc is created from it. With it or ``expected_revision``, the doc must still
    be at that revision (None: there is no doc), else ``DocumentConflict``. ``written`` collects the doc's bytes as this put left them."""
    doc = Path(doc).resolve()
    if starting_text is None and not doc.is_file():
        return [Problem(doc, 1, "the doc does not exist; create it first")]
    spec, problems = validate(kind, {**body, "tag": tag})
    if spec is None:
        return [Problem(doc, 1, p) for p in problems]
    with capsule_lock(doc):
        found_revision = content_revision(doc.read_bytes()) if doc.is_file() else None
        if (starting_text is not None or expected_revision is not None) and found_revision != expected_revision:
            raise DocumentConflict(doc, found_revision)
        try:
            text, newline = (starting_text, "\n") if starting_text is not None and found_revision is None else _read(doc)
        except UnicodeDecodeError:
            return [Problem(doc, 1, "the doc is not valid UTF-8")]
        current = next((b for b in parse_blocks(text, doc) if b.tag == tag), None)
        if current and current.kind != kind:
            return [Problem(doc, current.line, f"tag '{tag}' is a {current.kind} block here, not {kind}")]
        old = current.items if current else []
        spec = _with_basis(spec, old)
        if refused := _stated_moved(doc, current.line if current else 1, old, spec.statements):
            return refused
        if current:
            lines = text.split("\n")
            rendered = [current.indent + line for line in render_block(spec).split("\n")]
            new_text = "\n".join(lines[:current.line - 1] + rendered + lines[current.end_line:])
        else:
            new_text = text.rstrip("\n") + "\n\n" + render_block(spec) + "\n"
        tags = _tag_list(_front(new_text).get("tags"))
        if tag not in tags:
            try:
                new_text = merge_frontmatter(new_text, {"tags": tags + [tag]})
            except (ValueError, CapsuleError) as exc:
                return [Problem(doc, 1, f"the tag cannot be added to the doc's header: {' '.join(str(exc).split())}")]
        found = [p for p in check(load(root or docs_root(doc), {doc: new_text}), only=doc) if p.path == doc]
        if not found:
            _write(doc, new_text, newline, written)
            if removed is not None and current:
                kept = {e.text for s in spec.statements for e in s.exceptions}
                removed.extend((s, e) for s in current.items for e in s.exceptions if e.text not in kept)
        return found


class ProjectWrite(NamedTuple):
    doc: Path
    problems: list[Problem]
    removed: list
    #: The doc's bytes as the write left them; empty when it was refused.
    written: bytes


def _doc_for_tag(project: Path, tag: str) -> Path:
    """The tag's doc in the project: the one that holds its block (a valid one first), else the one whose own
    ``tag`` it is, else the first that lists it, else ``<tag>.md``, there or not. That one is in ``docs``, but a
    project that keeps its statement docs elsewhere gets it beside them: once ``docs`` exists, only it is read."""
    root, docs = _docs_in(project), Path(project).resolve() / "docs"
    found = load(root, containing=tag)
    block = found.by_tag().get(tag) or next((b for b in found.blocks if b.written_tag == tag), None)
    doc = block.path if block else found.own_tags.get(tag) or found.doc_tags.get(tag)
    if doc is None:
        everything = load(root) if root != docs else None
        doc = (root if everything and (everything.blocks or everything.doc_tags) else docs) / f"{tag}.md"
    return doc


def read_in_project(project: Path, tag: str) -> TagStatementsSpec:
    """The tag's doc in the project and its block there."""
    doc = _doc_for_tag(project, tag)
    if not doc.is_file():
        return TagStatementsSpec()
    raw = doc.read_bytes()
    text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
    block = next((b for b in parse_blocks(text, doc) if b.tag == tag), None)
    return TagStatementsSpec(kind=block.kind if block else None, block=block.spec if block else None,
                             path=str(doc), revision=content_revision(raw))


def put_in_project(project: Path, kind: str, tag: str, body: dict, title: str, expected_revision: Optional[str]) -> ProjectWrite:
    """``put`` for a caller that names a project and no doc; the tag's doc is created when it is not there."""
    root, doc = _docs_in(project), _doc_for_tag(project, tag)
    starting_text = merge_frontmatter(f"# {title}\n", {"id": mint_uuid(), "title": title})
    removed: list = []
    written: list[bytes] = []
    problems = put(doc, kind, tag, body, root, removed,
                   starting_text=starting_text, expected_revision=expected_revision, written=written)
    return ProjectWrite(doc, problems, removed, written[0] if written else b"")


def drop_in_project(project: Path, tag: str, expected_revision: str) -> ProjectWrite:
    """``remove`` for a caller that names a project and no doc."""
    root, doc = _docs_in(project), _doc_for_tag(project, tag)
    if not doc.is_file():
        raise DocumentConflict(doc, None)
    written: list[bytes] = []
    problems = remove(doc, tag, root, expected_revision=expected_revision, written=written)
    return ProjectWrite(doc, problems, [], written[0] if written else b"")


def remove(
    doc: Path, tag: str, root: Optional[Path] = None,
    *, expected_revision: Optional[str] = None, written: Optional[list[bytes]] = None,
) -> list[Problem]:
    """Delete the block carrying ``tag`` from ``doc``. Refused while another block depends on it, or
    while it holds a ``stated`` statement (:func:`_stated_moved`). A doc not at ``expected_revision``, when one
    is given, is a ``DocumentConflict``; ``written`` is as in ``put``."""
    doc = Path(doc).resolve()
    if not doc.is_file():
        return [Problem(doc, 1, f"no block has the tag '{tag}' in this doc")]
    with capsule_lock(doc):
        found_revision = content_revision(doc.read_bytes()) if doc.is_file() else None
        if expected_revision is not None and found_revision != expected_revision:
            raise DocumentConflict(doc, found_revision)
        try:
            text, newline = _read(doc)
        except UnicodeDecodeError:
            return [Problem(doc, 1, "the doc is not valid UTF-8")]
        current = next((b for b in parse_blocks(text, doc) if b.tag == tag), None)
        if current is None:
            return [Problem(doc, 1, f"no block has the tag '{tag}' in this doc")]
        users = [b.tag for b in load(root or docs_root(doc)).blocks if tag in b.depends_on]
        if users:
            return [Problem(doc, current.line, f"still depended on by: {', '.join(users)}")]
        if refused := _stated_moved(doc, current.line, current.items, []):
            return refused
        lines = text.split("\n")
        before, after = lines[:current.line - 1], lines[current.end_line:]
        while before and after and not before[-1].strip() and not after[0].strip():
            after = after[1:]
        _write(doc, "\n".join(before + after), newline, written)
        return []
