"""The mock: its screens, and the tree of nodes the reviewer walks -- validated, then compiled for the page.

    python3 -I tree.py validate <row.json>    # problems, one per line; exit 1 when there are any
    python3 -I tree.py show     <row.json>    # the walk, numbered and indented: the table the reviewer gets
    python3 -I tree.py compile  <row.json>    # {vars, screens, nodes} (JSON): MOCKIFY.tree for a hand-written fast mock

`screens` holds each screen ONCE, with its `buttons` (`opens` names the screen a button leads to). `tree` is a flat
list of nodes: a node shows one screen with one button highlighted, so one screen can be shown by many nodes. The
order of the list IS the walk (depth first): Next is the next node, Back the previous one. `parent` puts a node on a
side path of another node. Numbers (1, 1.1, 1.1.1) are computed here from the order and `parent`, never stored.

A highlighted button opens the screen of the next node. A node with no `highlight` is left with the bar's Next.
A node may `set` vars ("desk=on"): they hold from the node its button opens. A side path changes nothing for what
comes after it. A screen may assert its `state`; every node that shows it must be there with it.

Pure Python, no browser, milliseconds. `build_mock.py` refuses a mock with problems.
"""

from __future__ import annotations

import json
import pathlib
import re
import sys

# The device presets are data (assets/devices.json): add a device there, not here.
PRESETS = json.loads((pathlib.Path(__file__).resolve().parent.parent / "assets" / "devices.json").read_text())
DEVICES = ("desktop", *PRESETS)
ID = re.compile(r"[a-z0-9][a-z0-9_-]*")


def mock_input(row: dict) -> dict:
    return row.get("input", row)


def load_rows(path: str) -> list:
    """The rows in a file: `DM ds-rows` output, a list of rows, or one row."""
    doc = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    if isinstance(doc, dict) and "rows" in doc:
        doc = doc["rows"]
    return doc if isinstance(doc, list) else [doc] if doc else []


def load_row(row_path: str) -> dict:
    """The mock row's value from a file: the value itself, a row with `input`, or `DM ds-rows` output."""
    return mock_input((load_rows(row_path) or [{}])[0])


def _by_id(items, what: str, problems: list) -> dict:
    """The items by id, in order; a bad or repeated id is a problem and its item is left out."""
    out: dict = {}
    for item in items:
        iid = item.get("id")
        if not iid or not ID.fullmatch(str(iid)):
            problems.append(f"{what} id {iid!r}: lower-case letters, digits, - and _ only")
        elif iid in out:
            problems.append(f"{iid}: two {what}s have this id")
        else:
            out[iid] = item
    return out


def _vars(mock: dict, problems: list) -> tuple:
    """(initial values, a reader of `var=value` lists that reports what is not declared)."""
    declared, initial = {}, {}
    for v in mock.get("vars") or []:
        name, values = v.get("name"), list(v.get("values") or [])
        if not name or name in declared:
            problems.append(f"var {name!r}: missing or declared twice")
            continue
        if v.get("initial") not in values:
            problems.append(f"var {name}: initial {v.get('initial')!r} is not one of {values}")
        declared[name], initial[name] = values, v.get("initial")

    def assigns(items, where: str) -> dict:
        got = {}
        for item in items or []:
            name, eq, value = (part.strip() for part in str(item).partition("="))
            if not eq or not name:
                problems.append(f"{where}: {item!r} is not `var=value`")
            elif name not in declared:
                problems.append(f"{where}: no var {name!r} (declared: {sorted(declared) or 'none'})")
            elif value not in declared[name]:
                problems.append(f"{where}: {name}={value!r} is not one of {declared[name]}")
            else:
                got[name] = value
        return got

    return initial, assigns


def _screens(mock: dict, problems: list) -> dict:
    """The screens by id, persona and device resolved from the mock's defaults."""
    personas, guide = {p.get("id") for p in mock.get("personas") or []}, mock.get("guide")
    screens = _by_id(mock.get("screens") or [], "screen", problems)
    for sid, s in screens.items():
        who, device = s.get("persona") or mock.get("persona") or "", s.get("device") or mock.get("device") or "desktop"
        screens[sid] = {**s, "persona": who, "device": device}
        if s.get("tag") not in (None, "existing", "new"):
            problems.append(f"{sid}: tag {s.get('tag')!r} is not existing | new")
        if device not in DEVICES:
            problems.append(f"{sid}: device {device!r} is not one of {list(DEVICES)}")
        if who and who not in personas:
            problems.append(f"{sid}: persona {who!r} is not one of the mock's personas {sorted(personas)}")
        elif not who and len(personas) > 1:
            problems.append(f"{sid}: names no persona -- the mock has several, so every screen says whose it is")
        if s.get("tag") == "new" and s.get("changes"):
            problems.append(f"{sid}: a new screen carries no `changes` -- everything on it is new")
        if guide and (s.get("changes") or s.get("decisions")):
            problems.append(f"{sid}: a guide shows the product as it is -- no changes, no decisions")
        used = set()
        for b in s.get("buttons") or []:
            bid = b.get("id")
            if not bid or bid in used:
                problems.append(f"{sid}: button id {bid!r} is missing or used twice")
            used.add(bid)
            if b.get("opens") and b["opens"] not in screens:
                problems.append(f"{sid}.{bid}: opens {b['opens']!r}, which is not a screen")
        for d in s.get("decisions") or []:
            if not isinstance(d, dict) or not d.get("id") or not str(d.get("question") or "").strip():
                problems.append(f"{sid}: decision {d!r} is not {{id, question}}")
        changes = s.get("changes") or []
        if len({c.get("id") for c in changes}) != len(changes):
            problems.append(f"{sid}: a change id is used twice")
        for c in changes:
            if (c.get("mode") or "place") == "screen" and c.get("to") not in screens:
                problems.append(f"{sid}: change {c.get('id')} opens {c.get('to')!r}, which is not a screen")
    return screens


def _nodes(mock: dict, screens: dict, problems: list) -> list:
    """The nodes in walk order, each with num / depth / state."""
    initial, assigns = _vars(mock, problems)
    listed = _by_id(mock.get("tree") or [], "node", problems)
    out: dict = {}          # node id -> its compiled node, in order
    count: dict = {}        # parent id (None = the main path) -> how many children it has so far
    last: dict = {}         # parent id -> its latest child
    path: list = []         # the previous node and its ancestors, root first
    order = list(listed.values())
    for k, n in enumerate(order):
        nid, up, sid = n["id"], n.get("parent"), n.get("screen")
        if sid not in screens:
            problems.append(f"{nid}: shows {sid!r}, which is not a screen")
        if up is not None and up not in path:
            problems.append(f"{nid}: parent {up!r} is not a node" if up not in listed
                            else f"{nid}: its parent {up!r} comes after it -- a node follows its parent" if up not in out
                            else f"{nid}: its parent {up!r} already ended -- keep each side path together, right after its node")
            continue
        count[up] = count.get(up, 0) + 1
        num = (f"{out[up]['num']}." if up else "") + str(count[up])
        elder = out.get(last.get(up))
        if up and count[up] == 1:                       # opened from its parent
            state = {**out[up]["state"], **out[up]["_set"]}
        elif elder:                                     # goes on from the node before it on this path
            state = {**elder["state"], **({} if count.get(elder["id"]) else elder["_set"])}
        else:
            state = dict(initial)
        path = path[:path.index(up) + 1] + [nid] if up else [nid]
        last[up] = nid
        out[nid] = {"id": nid, "screen": sid, "highlight": n.get("highlight") or None, "parent": up, "num": num,
                    "depth": num.count("."), "when": n.get("when"), "do": n.get("do"), "skip": n.get("skip"),
                    "state": state, "_set": assigns(n.get("set"), f"{nid}.set")}
        for name, value in assigns((screens.get(sid) or {}).get("state"), f"{sid}.state").items():
            if state.get(name) != value:
                problems.append(f"{nid}: shows {sid}, which asserts {name}={value}, but the way here leaves {name}={state.get(name)}")
        if mock.get("guide") and not str(n.get("do") or "").strip():
            problems.append(f"{nid}: a guide step needs `do` -- the instruction its reader follows")

        after = order[k + 1] if k + 1 < len(order) else None
        if n.get("set") and not (after and after.get("parent") in (nid, up)):
            problems.append(f"{nid}: sets {', '.join(n['set'])}, but nothing follows it on its path -- a side path changes nothing after it")
        if n.get("highlight") and sid in screens:
            button = next((b for b in screens[sid].get("buttons") or [] if b.get("id") == n["highlight"]), None)
            if not button:
                problems.append(f"{nid}: highlights {n['highlight']!r}, which is not a button of {sid}")
            elif not button.get("opens"):
                problems.append(f"{nid}: highlights {n['highlight']!r}, which opens no screen")
            elif not after or after.get("screen") != button["opens"]:
                problems.append(f"{nid}: {n['highlight']!r} opens {button['opens']}, but the next node "
                                + (f"({after['id']}) shows {after.get('screen')}" if after else "is not there: this is the last one"))
    for sid in screens:
        if not any(n.get("screen") == sid for n in order):
            problems.append(f"{sid}: no node shows it -- it is not in the walk")
    return [{k: v for k, v in n.items() if k != "_set"} for n in out.values()]


def check(row: dict) -> tuple:
    """(what the page carries: {vars, screens, nodes}, problems). Use the first only when `problems` is empty."""
    mock, problems = mock_input(row), []
    if not isinstance(mock.get("tree"), list) or not isinstance(mock.get("screens"), list) or not mock["tree"]:
        return {"vars": [], "screens": [], "nodes": []}, ["the mock needs `screens` and `tree`, two lists (SKILL.md Phase 1)"]
    screens = _screens(mock, problems)
    nodes = _nodes(mock, screens, problems)
    return {"vars": mock.get("vars") or [], "screens": list(screens.values()), "nodes": nodes}, list(dict.fromkeys(problems))


def validate(row: dict) -> list:
    """Every problem in the mock, as one line each; [] when it is sound."""
    return check(row)[1]


def compile_tree(row: dict) -> dict:
    """What the page carries. Raises on a bad mock."""
    compiled, problems = check(row)
    if problems:
        raise ValueError("the mock tree has problems:\n  - " + "\n  - ".join(problems))
    return compiled


def button_of(screen: dict, node: dict) -> dict | None:
    """The button a node highlights."""
    return next((b for b in screen.get("buttons") or [] if b.get("id") == node.get("highlight")), None)


def show(compiled: dict) -> str:
    screens, lines = {s["id"]: s for s in compiled["screens"]}, []
    for n in compiled["nodes"]:
        s = screens[n["screen"]]
        press = button_of(s, n)
        state = " ".join(f"{k}={v}" for k, v in n["state"].items())
        when = f"({n['when']}) " if n.get("when") else ""
        lines.append(f"{'  ' * n['depth']}{n['num']:<6} {when}{s['title']}"
                     + (f"  →  {press.get('label') or press['id']}" if press else "")
                     + f"  ·  {s.get('persona') or '-'}  ·  {s.get('tag') or 'existing'}" + (f"  ·  {state}" if state else ""))
    return "\n".join(lines)


def main() -> None:
    if len(sys.argv) != 3 or sys.argv[1] not in ("validate", "show", "compile"):
        sys.exit(__doc__)
    compiled, problems = check(load_row(sys.argv[2]))
    if problems:
        print("\n".join(f"- {p}" for p in problems))
        sys.exit(1)
    print({"compile": lambda: json.dumps(compiled, ensure_ascii=False), "show": lambda: show(compiled),
           "validate": lambda: f"OK: {len(compiled['screens'])} screens, {len(compiled['nodes'])} nodes"}[sys.argv[1]]())


if __name__ == "__main__":
    main()
