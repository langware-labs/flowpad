"""langit map mechanics: the tags a project has, the check of a map, and the page that shows it.

Run with the worker's own interpreter -- ``"$FLOWPAD_PYTHON" <skill>/scripts/tag_map_ctl.py <verb> ...``.
Every call goes to THIS instance's backend through the ``flow`` CLI's gate-safe transport.
Output: one JSON object, ``{"ok": true, ...}`` or ``{"ok": false, "error": ...}`` with exit 1. No tag is written.

  tree              every tag of this session's project: name, title, description, status, count
  check FILE        what is wrong with the map in FILE, one sentence each: {problems, documents, tags, existing, new}
  show FILE         check it, then open it beside the chat: the same, with {page}. With problems it opens nothing.
                    The same FILE again opens the same page, where what the person changed or rejected is kept

FILE is a ``tags.map`` value (``flow_sdk/schema/data_spec/tag_map_spec.py``) whose ``items`` may be file paths, a relative one from the folder this runs in.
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

PAGE = Path(__file__).resolve().parents[1] / "tag-map.html"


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


def _with_colors(tags: list[dict], tree: dict[str, dict]) -> None:
    """A color for each tag that has none: one per group of the palette, and a tag under it takes its group's."""
    from flow_sdk.stream_inbox.classification import _PALETTE  # noqa: PLC0415

    has = {tag["name"]: tag.get("color") or tree.get(tag["name"], {}).get("color") for tag in tags}
    roots = {name.split(".")[0] for name in has}
    depth = 2 if len(roots) == 1 and len(has) > 1 else 1   # with one root over everything, the groups are what is under it
    free = [hex_ for hex_ in _PALETTE if hex_ not in has.values()] or list(_PALETTE)
    groups = list(dict.fromkeys(".".join(name.split(".")[:depth]) for name in has))
    for at, group in enumerate(groups):
        has[group] = has.get(group) or free[at % len(free)]
    for tag in tags:
        tag["color"] = has[tag["name"]] or has[".".join(tag["name"].split(".")[:depth])]


def _place(said: dict, loc: tuple) -> str:
    """Where in the map a mistake is: the tag by the name it is given there, and the field."""
    if len(loc) > 1 and loc[0] == "tags":
        return " ".join([f"tag {said['tags'][loc[1]].get('name') or loc[1] + 1!r}", *map(str, loc[2:])])
    return ".".join(map(str, loc)) or "The map"


def _read(file: str) -> tuple[Any, dict, dict]:
    """The map in ``file`` with ids for its documents and a color for each tag, the report on it, and the session."""
    from pydantic import ValidationError  # noqa: PLC0415

    from flow_sdk.builtin.tag import RESERVED_ROOTS  # noqa: PLC0415
    from flow_sdk.schema.data_spec.tag_map_spec import TagMapSpec  # noqa: PLC0415
    from flow_sdk.tags.grammar import tag_ancestors  # noqa: PLC0415

    path, session = Path(file).expanduser().resolve(), _session()
    said = json.loads(path.read_text(encoding="utf-8"))
    project = said.setdefault("project", session.get("project_id"))
    try:
        given = TagMapSpec.model_validate(said).model_dump()
    except ValidationError as exc:
        return None, {"problems": [f"{_place(said, e['loc'])}: {e['msg'].removeprefix('Value error, ')}" for e in exc.errors()]}, session

    tree = {name: tag for tag in _tree(project) for name in (*tag["was"], tag["name"])}   # a name it had still means it
    problems = [f"{tag['name']} is under Flowpad's own \"{tag['name'].split('.')[0]}\". Leave it out, or choose another name."
                for tag in given["tags"] if tag["name"].split(".")[0] in RESERVED_ROOTS or tree.get(tag["name"], {}).get("system")]
    if problems:
        return None, {"problems": problems}, session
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
                problems.append(f"{up} is above {tag['name']}, and it is not in the map. Add it, with a title and a description.")

    refs = list(dict.fromkeys(item for tag in tags for item in tag["items"]))
    with ThreadPoolExecutor(8) as pool:
        found = dict(zip(refs, pool.map(_document, refs)))
    problems += [doc["problem"] for doc in found.values() if "problem" in doc]
    problems += [f"{ref} is in another project. A map is of one project." for ref, doc in found.items() if doc.get("project", project) != project]
    holds = {name.rpartition(".")[0] for name in names}
    for tag in tags:
        if tag["name"] not in tree:
            if missing := [field for field in ("title", "description") if not (tag.get(field) or "").strip()]:
                problems.append(f"{tag['name']} is new and has no {' and no '.join(missing)}.")
            if not tag["items"] and tag["name"] not in holds:
                problems.append(f"{tag['name']} is new and on no document. Put it on one, or leave it out.")
        tag["items"] = list(dict.fromkeys(found[ref]["typeid"] for ref in tag["items"] if "typeid" in found[ref]))
    _with_colors(tags, tree)
    existing = sum(tag["name"] in tree for tag in tags)
    report = {"problems": problems, "documents": len({item for tag in tags for item in tag["items"]}),
              "tags": len(tags), "existing": existing, "new": len(tags) - existing}
    return (None if problems else TagMapSpec.model_validate(given)), report, session


def cmd_check(args) -> dict:
    return _read(args.file)[1]


def cmd_show(args) -> dict:
    from flow_sdk.schema.data_spec.nano_app_spec import APP_FILE, with_manifest_keys  # noqa: PLC0415
    from flow_sdk.values import tagged_json  # noqa: PLC0415

    value, report, session = _read(args.file)
    if value is None:
        return report
    slug = re.sub(r"[^a-z0-9]+", "-", Path(args.file).stem.lower()).strip("-") or "map"
    folder = Path(session["assets_folder"]["path"]) / f"tag-map-{slug}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{value.spec_kind}.value.json").write_text(tagged_json(value, value.spec_kind), encoding="utf-8")
    # Its tab is called by the subject, not "Tag map".
    (folder / APP_FILE).write_text(with_manifest_keys(PAGE.read_text(encoding="utf-8"), {"title": value.subject}), encoding="utf-8")
    _call("POST", f"/graph/agentic_process/{session['id']}/show", {"path": str(folder / APP_FILE)})
    return {**report, "page": str(folder / APP_FILE)}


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
