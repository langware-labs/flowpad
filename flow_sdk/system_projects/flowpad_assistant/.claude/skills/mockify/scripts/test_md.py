"""`mockify test`: write an approved test mock as a manual-regression scenario (.md).

    $FLOWPAD_PYTHON -I test_md.py <mock-row.json> <repo root> [--replace]

Reads the mock row (a value, a row with `input`, or `DM ds-rows` output) -- one that passed validate_mock.py,
which checks a test mock is the current UI -- and writes `<repo>/<test_md>` in the format of
ui/tests/manual_regression/*.md: `test N:` blocks of bullets.
  test 1      the main path (the nodes with no parent)
  test 2..N   one per side path: the way to the node it leaves from, then the path
Nodes in a row that show one screen are one stop. Per stop: `url` -> `- navigate to {APP_URL}<url>`; each `expect` ->
`- validate …`; the button that opens the next stop -> `- click "<label>" — <does>`; a stop no button opens ->
`- when <when>`.
An existing file needs --replace, which keeps its id. Prints {ok, written, tests, screens_without_expect}.
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))   # -I leaves the script's folder off the path
from mock_project import fail, out  # noqa: E402
from tree import compile_tree, load_row  # noqa: E402


def paths(nodes: list[dict]) -> list[tuple[dict, list[dict]]]:
    """(the first node, the nodes) per test: the main path, then every side path from the start of the walk."""
    kids: dict = {}
    for n in nodes:
        kids.setdefault(n["parent"], []).append(n)
    by_id = {n["id"]: n for n in nodes}

    def way_to(node: dict) -> list[dict]:
        before = kids[node["parent"]][: kids[node["parent"]].index(node) + 1]
        return (way_to(by_id[node["parent"]]) if node["parent"] else []) + before

    tests = [(nodes[0], kids[None])]
    for n in nodes:
        if side := kids.get(n["id"]):
            last = nodes.index(side[-1])   # where its last button goes back to belongs to the test
            back = nodes[last + 1: last + 2] if side[-1]["highlight"] else []
            tests.append((side[0], way_to(n) + side + back))
    return tests


def bullets(nodes: list[dict], screens: dict) -> list[str]:
    stops = [n for n, after in zip(nodes, [*nodes[1:], None]) if not after or after["screen"] != n["screen"]]
    out: list[str] = []
    for n, after in zip(stops, [*stops[1:], None]):
        s = screens[n["screen"]]
        if s.get("url"):
            out.append(f"- navigate to {{APP_URL}}{s['url']}")
        out += [f"- validate {e}" for e in s.get("expect") or []]
        if not after:
            break
        opens = [b for b in s.get("buttons") or [] if b.get("opens") == after["screen"]]
        button = next((b for b in opens if b["id"] == n["highlight"]), opens[0] if opens else None)
        if button:
            out.append(f'- click "{button["label"]}"' + (f" — {button['does']}" if button.get("does") else ""))
        elif after["when"]:
            out.append(f"- when {after['when']}")
        else:
            out.append(f"- go on to {screens[after['screen']]['title']}")
    return out


def main() -> None:
    replace = "--replace" in sys.argv
    args = [a for a in sys.argv[1:] if a != "--replace"]
    if len(args) != 2:
        fail("usage: test_md.py <mock-row.json> <repo root> [--replace]")
    mock = load_row(args[0])
    repo = pathlib.Path(args[1]).resolve()
    if not mock.get("test_md"):
        fail("the mock has no test_md: it is not a test mock")
    target = (repo / mock["test_md"]).resolve()
    if repo not in target.parents or target.suffix != ".md":
        fail(f"test_md must be a .md inside the repo: {mock['test_md']}")
    exists = target.exists()
    if exists and not replace:
        fail(f"{mock['test_md']} exists; pass --replace to overwrite it")

    compiled = compile_tree(mock)
    screens = {s["id"]: s for s in compiled["screens"]}
    tests = paths(compiled["nodes"])
    lines: list[str] = []
    for n, (first, nodes) in enumerate(tests, 1):
        lines.append(f"test {n}: {mock['title']} — {'main path' if n == 1 else first['when'] or screens[first['screen']]['title']}")
        if mock.get("setup"):
            lines.append(f"- setup: {mock['setup']}")
        lines += bullets(nodes, screens) + [""]

    from flow_sdk.api.api_types.identifier import mint_uuid
    from flow_sdk.assets.document import write_document
    target.parent.mkdir(parents=True, exist_ok=True)
    # an existing file keeps its id: write_document never replaces an identity
    write_document(target, body="\n".join(lines), fields=None if exists else {"id": mint_uuid()})
    out(written=str(target), tests=len(tests), screens_without_expect=[s for s in screens if not screens[s].get("expect")])


if __name__ == "__main__":
    main()
