"""langit map mechanics: the tags a project has, the check of a map, and the screen that shows it.

Run with the worker's own interpreter -- ``"$FLOWPAD_PYTHON" <skill>/scripts/tag_map_ctl.py <verb> ...``.
Every call goes to THIS instance's backend through the ``flow`` CLI's gate-safe transport.
Output: one JSON object, ``{"ok": true, ...}`` or ``{"ok": false, "error": ...}`` with exit 1. No tag is written.

  tree              every tag of this session's project: name, title, description, status, count
  check FILE        what is wrong with the map in FILE, one sentence each: {problems, documents, tags, existing, new}
  show FILE         check it, then open it beside the chat: the same, with {map}, the file that is open. With problems
                    it opens nothing

FILE is a ``tags.map`` value (``flow_sdk/schema/data_spec/tag_map_spec.py``) whose ``items`` may be file paths, a relative one from the folder this runs in.
The person works in the file that is open: later changes are made in it, not in the FILE it came from. What it lacks because of
the person (a tag with no description, on no document) is in ``notes`` there, and stops nothing.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import quote

#: A map that is open: ``<the session's files>/tag-map-<subject>/<MAP_FILE>``.
MAP_FILE = "tags.map.value.json"


def _call(method: str, path: str, body: Any = None) -> Any:
    from flow_sdk.cli.commands._common import bad_response_message, discover_port, local_request  # noqa: PLC0415

    resp = local_request(method, f"http://127.0.0.1:{discover_port()}/api/v1{path}", json=body if method != "GET" else None, timeout=60)
    try:
        envelope = resp.json() or {}
    except ValueError:
        raise RuntimeError(bad_response_message(resp)) from None
    if resp.status_code >= 400 or str(envelope.get("status")).lower() == "fail":
        raise RuntimeError(f"HTTP {resp.status_code}: {envelope.get('message') or resp.reason}")
    return envelope.get("data")


def _session() -> dict:
    from flow_sdk.cli.commands._common import current_process_id  # noqa: PLC0415

    process = current_process_id()
    if not process:
        raise RuntimeError("Run this inside a Flowpad session: the map belongs to the session's project.")
    return _call("GET", f"/graph/agentic_process/{process}")


def _tree(project: "str | None") -> list[dict]:
    return (_call("GET", "/graph/tag/tree" + (f"?project={project}" if project else "")) or {}).get("tags") or []


def cmd_tree(args) -> dict:
    project = _session().get("project_id")
    return {"project": project, "tags": [
        {key: tag.get(key) for key in ("name", "title", "description", "status", "count")} for tag in _tree(project) if not tag.get("system")]}


def _document(ref: str) -> dict:
    """``{typeid, project}`` of a file path or a typeid; ``{problem}`` when nothing is there."""
    from flow_sdk.api.api_types.identifier import is_valid_entity_id  # noqa: PLC0415
    from flow_sdk.cli.commands._common import caller_abs_path  # noqa: PLC0415

    try:
        type_, _, id_ = ref.partition("-")
        if is_valid_entity_id(id_):   # else a path: one with a dash in it reads as a typeid too
            row = _call("GET", f"/graph/{type_}/{id_}")
        else:
            row = _call("GET", f"/assets/resolve?path={quote(caller_abs_path(ref))}")["entity"]
    except RuntimeError:
        row = None
    return {"typeid": f"{row['type']}-{row['id']}", "project": row.get("project_id")} if row else {"problem": f"{ref} is not a document Flowpad can find."}


def _with_colors(tags: list[dict], tree: dict[str, dict], decided: set[str]) -> None:
    """A color for each tag that has none: one per group of the palette, and a tag under it takes its group's.
    ``decided``: the tags whose color the map says, none included."""
    from flow_sdk.stream_inbox.classification import _PALETTE  # noqa: PLC0415

    has = {tag["name"]: tag.get("color") or tree.get(tag["name"], {}).get("color") for tag in tags}
    roots = {name.split(".")[0] for name in has}
    depth = 2 if len(roots) == 1 and len(has) > 1 else 1   # with one root over everything, the groups are what is under it
    free = [hex_ for hex_ in _PALETTE if hex_ not in has.values()] or list(_PALETTE)
    groups = list(dict.fromkeys(".".join(name.split(".")[:depth]) for name in has))
    for at, group in enumerate(groups):
        has[group] = has.get(group) or free[at % len(free)]
    for tag in tags:
        if tag["name"] not in decided:
            tag["color"] = has[tag["name"]] or has[".".join(tag["name"].split(".")[:depth])]


def _place(said: dict, loc: tuple) -> str:
    """Where in the map a mistake is: the tag by the name it is given there, and the field."""
    if len(loc) > 1 and loc[0] == "tags":
        return " ".join([f"tag {said['tags'][loc[1]].get('name') or loc[1] + 1!r}", *map(str, loc[2:])])
    return ".".join(map(str, loc)) or "The map"


def _asked(args) -> tuple[Path, str, dict, bool]:
    """The file asked about, its text, the session, and whether it is the file of a map that is open."""
    path, session = Path(args.file).expanduser().resolve(), _session()
    is_open = path.name == MAP_FILE and path.parent.parent == Path(session["assets_folder"]["path"]).resolve()
    return path, path.read_text(encoding="utf-8"), session, is_open


def _read(text: str, session: dict, is_open: bool) -> tuple[Any, dict]:
    """The map with ids for its documents and a color for each tag, and the report on it."""
    from pydantic import ValidationError  # noqa: PLC0415

    from flow_sdk.builtin.tag import RESERVED_ROOTS  # noqa: PLC0415
    from flow_sdk.schema.data_spec.tag_map_spec import TagMapSpec  # noqa: PLC0415
    from flow_sdk.tags.grammar import tag_ancestors  # noqa: PLC0415

    said = json.loads(text)
    said.pop("spec_kind", None)
    project = said.setdefault("project", session.get("project_id"))
    try:
        given = TagMapSpec.model_validate(said).model_dump()
    except ValidationError as exc:
        return None, {"problems": [f"{_place(said, e['loc'])}: {e['msg'].removeprefix('Value error, ')}" for e in exc.errors()]}

    tree = {name: tag for tag in _tree(project) for name in (*tag["was"], tag["name"])}   # a name it had still means it
    problems = [f"{tag['name']} is under Flowpad's own \"{tag['name'].split('.')[0]}\". Leave it out, or choose another name."
                for tag in given["tags"] if tag["name"].split(".")[0] in RESERVED_ROOTS or tree.get(tag["name"], {}).get("system")]
    if problems:
        return None, {"problems": problems}
    notes: list[str] = []

    def lacks(what: str, fix: str = "") -> None:   # in an open map the person did it: added a tag, or took one off
        notes.append(what) if is_open else problems.append(f"{what} {fix}".rstrip())

    tags = given["tags"]
    names = {tag["name"] for tag in tags}
    for tag in list(tags):   # a tag above that the project has is only shown: nothing to write for it
        for up in reversed(tag_ancestors(tag["name"])):
            if up in names:
                continue
            names.add(up)
            if up in tree:
                tags.insert(0, {"name": up, "items": []})
            else:
                lacks(f"{up} is above {tag['name']}, and it is not in the map.", "Add it, with a title and a description.")

    refs = list(dict.fromkeys(item for tag in tags for item in tag["items"]))
    with ThreadPoolExecutor(8) as pool:
        found = dict(zip(refs, pool.map(_document, refs)))
    for doc in found.values():
        if "problem" in doc:
            lacks(doc["problem"])
    problems += [f"{ref} is in another project. A map is of one project." for ref, doc in found.items() if doc.get("project", project) != project]
    holds = {name.rpartition(".")[0] for name in names}
    for tag in tags:
        if tag["name"] not in tree:
            if missing := [field for field in ("title", "description") if not (tag.get(field) or "").strip()]:
                lacks(f"{tag['name']} is new and has no {' and no '.join(missing)}.")
            if not tag["items"] and tag["name"] not in holds:
                lacks(f"{tag['name']} is new and on no document.", "Put it on one, or leave it out.")
        elif not is_open:
            tag["items"] = []   # its documents are read live; in an open map these are what an approval has not reached
        tag["items"] = list(dict.fromkeys(found[ref]["typeid"] for ref in tag["items"] if "typeid" in found[ref]))
    _with_colors(tags, tree, {tag["name"] for tag in said["tags"] if "color" in tag} if is_open else set())
    existing = sum(tag["name"] in tree for tag in tags)
    report = {"problems": problems, **({"notes": notes} if notes else {}), "documents": len(refs),
              "tags": len(tags), "existing": existing, "new": len(tags) - existing}
    return (None if problems else TagMapSpec.model_validate(given)), report


def cmd_check(args) -> dict:
    _path, *asked = _asked(args)
    return _read(*asked)[1]


def cmd_show(args) -> dict:
    from flow_sdk.capsules.atomic import atomic_write  # noqa: PLC0415
    from flow_sdk.values import tagged_json  # noqa: PLC0415

    path, text, session, is_open = _asked(args)
    value, report = _read(text, session, is_open)
    if value is None:
        return report
    if is_open:
        if path.read_text(encoding="utf-8") != text:   # the person changed it meanwhile: their change is kept
            return cmd_show(args)
    else:
        slug = re.sub(r"[^a-z0-9]+", "-", path.stem.lower()).strip("-") or "map"
        path = Path(session["assets_folder"]["path"]).resolve() / f"tag-map-{slug}" / MAP_FILE
        if path.exists():
            return {"problems": [f"This map is open already. Make the change in {path}, where the person's own changes are, and show that file."]}
        path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, tagged_json(value, value.spec_kind).encode("utf-8"))
    _call("POST", f"/graph/agentic_process/{session['id']}/show", {"path": str(path)})
    return {**report, "map": str(path)}


VERBS = {
    "tree": (cmd_tree, []),
    "check": (cmd_check, [("file", {})]),
    "show": (cmd_show, [("file", {})]),
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    subs = parser.add_subparsers(dest="verb", required=True)
    for name, (_fn, params) in VERBS.items():
        sub = subs.add_parser(name)
        for flag, kwargs in params:
            sub.add_argument(flag, **kwargs)
    args = parser.parse_args(argv)
    try:
        payload = VERBS[args.verb][0](args)
    except Exception as exc:  # noqa: BLE001 -- the contract is one JSON object, always
        print(json.dumps({"ok": False, "error_code": type(exc).__name__, "error": str(exc)}))  # noqa: T201
        return 1
    print(json.dumps({"ok": True, **payload}, default=str, ensure_ascii=False))  # noqa: T201 -- the contract IS stdout
    return 0


if __name__ == "__main__":
    sys.exit(main())
