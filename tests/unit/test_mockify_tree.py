"""The mockify mock (skill script `tree.py`): screens, and the tree of nodes that walks them. The validator names every
broken link, so a mock whose Next, numbers or highlights would lie is never built."""

import importlib.util
import sys
from pathlib import Path

import pytest

_PATH = Path(__file__).parents[2] / "flow_sdk/system_projects/flowpad_assistant/.claude/skills/mockify/scripts/tree.py"
_spec = importlib.util.spec_from_file_location("mockify_tree", _PATH)
tree = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tree)


def _screen(sid, buttons=None, **extra):
    return {
        "id": sid,
        "title": sid,
        "app": "X",
        "buttons": [{"id": b, "label": b, "opens": to} for b, to in (buttons or {}).items()],
        **extra,
    }


def _node(nid, screen, highlight=None, parent=None, **extra):
    return {
        "id": nid,
        "screen": screen,
        **({"highlight": highlight} if highlight else {}),
        **({"parent": parent} if parent else {}),
        **extra,
    }


def _mock():
    """One page shown by three nodes, each with another button lit; one side path two levels deep."""
    return {
        "vars": [{"name": "desk", "values": ["off", "on"], "initial": "off"}],
        "screens": [
            _screen("home", {"try": "try", "gear": "settings", "deploy": "done"}),
            _screen("try", {"close": "home"}),
            _screen("settings", {"about": "about", "back": "home", "off": None}),
            _screen("about", {"back": "settings"}),
            _screen("done", state=["desk=on"]),
        ],
        "tree": [
            _node("home-try", "home", "try"),
            _node("try-1", "try", parent="home-try"),
            _node("home-gear", "home", "gear"),
            _node("set-about", "settings", "about", "home-gear"),
            _node("about-1", "about", "back", "set-about"),
            _node("set-end", "settings", parent="home-gear"),
            _node("home-deploy", "home", "deploy", set=["desk=on"]),
            _node("done-1", "done"),
        ],
    }


def test_the_list_order_is_the_walk_and_numbers_follow_the_parents():
    assert tree.validate(_mock()) == []
    nodes = tree.compile_tree(_mock())["nodes"]
    assert [(n["num"], n["screen"], n["highlight"]) for n in nodes] == [
        ("1", "home", "try"),
        ("1.1", "try", None),
        ("2", "home", "gear"),
        ("2.1", "settings", "about"),
        ("2.1.1", "about", "back"),
        ("2.2", "settings", None),
        ("3", "home", "deploy"),
        ("4", "done", None),
    ]
    assert [n["depth"] for n in nodes] == [0, 1, 0, 1, 2, 1, 0, 0]


def test_a_press_sets_vars_for_what_it_opens_and_a_side_path_changes_nothing_after_it():
    mock = _mock()
    assert [n["state"]["desk"] for n in tree.compile_tree(mock)["nodes"]] == ["off"] * 7 + ["on"]
    mock["tree"][3]["set"] = ["desk=on"]  # set-about opens about-1, then the path goes on without it
    assert [n["state"]["desk"] for n in tree.compile_tree(mock)["nodes"]] == ["off"] * 4 + ["on", "off", "off", "on"]


@pytest.mark.parametrize(
    "break_it, says",
    [
        (lambda m: m["tree"][0].update(screen="nowhere"), "home-try: shows 'nowhere', which is not a screen"),
        (
            lambda m: m["tree"][0].update(highlight="ghost"),
            "home-try: highlights 'ghost', which is not a button of home",
        ),
        (lambda m: m["tree"][3].update(highlight="off"), "set-about: highlights 'off', which opens no screen"),
        (
            lambda m: m["tree"][0].update(highlight="gear"),
            "home-try: 'gear' opens settings, but the next node (try-1) shows try",
        ),
        (lambda m: (m["tree"].pop(), m["screens"].pop()), "which is not a screen"),
        (lambda m: m["tree"].pop(), "home-deploy: 'deploy' opens done, but the next node is not there"),
        (lambda m: m["tree"][1].update(parent="ghost"), "try-1: parent 'ghost' is not a node"),
        (lambda m: m["tree"][1].update(parent="home-gear"), "try-1: its parent 'home-gear' comes after it"),
        (lambda m: m["tree"][5].update(parent="home-try"), "set-end: its parent 'home-try' already ended"),
        (lambda m: m["tree"][7].update(id="try-1"), "try-1: two nodes have this id"),
        (lambda m: m["screens"].append(_screen("orphan")), "orphan: no node shows it"),
        (
            lambda m: m["screens"][0]["buttons"][0].update(opens="ghost"),
            "home.try: opens 'ghost', which is not a screen",
        ),
        (lambda m: m["tree"][6].update(set=["desk=maybe"]), "desk='maybe' is not one of"),
        (
            lambda m: m["tree"][6].pop("set"),
            "done-1: shows done, which asserts desk=on, but the way here leaves desk=off",
        ),
        (lambda m: m["tree"][5].update(set=["desk=on"]), "set-end: sets desk=on, but nothing follows it on its path"),
        (
            lambda m: m["screens"][0].update(changes=[{"id": "c1", "title": "x", "mode": "screen", "to": "ghost"}]),
            "change c1 opens 'ghost'",
        ),
        (lambda m: m.update(tree={"root": "home"}), "the mock needs `screens` and `tree`"),
    ],
)
def test_validate_names_the_broken_link(break_it, says):
    mock = _mock()
    break_it(mock)
    assert any(says in problem for problem in tree.validate(mock)), tree.validate(mock)


def test_a_guide_needs_an_instruction_on_every_step_and_shows_no_changes():
    row = {
        "guide": True,
        "screens": [_screen("a", {"go": "b"}), _screen("b", changes=[{"id": "c1", "title": "x"}])],
        "tree": [_node("a-1", "a", "go", do="Press Go"), _node("b-1", "b")],
    }
    problems = tree.validate(row)
    assert any(p.startswith("b-1: a guide step needs `do`") for p in problems), problems
    assert any(p.startswith("b: a guide shows the product as it is") for p in problems), problems
    assert not [p for p in problems if p.startswith("a")]


def test_a_test_mock_writes_one_test_per_side_path_and_never_a_stop_twice():
    spec = importlib.util.spec_from_file_location("mockify_test_md", _PATH.with_name("test_md.py"))
    test_md = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(test_md)
    sys.path.remove(str(_PATH.parent))
    compiled = tree.compile_tree(_mock())
    screens = {s["id"]: {**s, "expect": [s["id"]]} for s in compiled["screens"]}
    told = [test_md.bullets(nodes, screens) for _first, nodes in test_md.paths(compiled["nodes"])]
    assert told == [
        ["- validate home", '- click "deploy"', "- validate done"],
        ["- validate home", '- click "try"', "- validate try"],
        ["- validate home", '- click "gear"', "- validate settings"],
        [
            "- validate home",
            '- click "gear"',
            "- validate settings",
            '- click "about"',
            "- validate about",
            '- click "back"',
            "- validate settings",
        ],
    ]
