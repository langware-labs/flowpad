"""chartit's component_tree format: the check every chart passes, and its one-file HTML copy."""
import importlib.util
import re
import json
from pathlib import Path

SKILL = Path(__file__).resolve().parents[2] / "flow_sdk/system_projects/flowpad_assistant/.claude/skills/chartit"
TEMPLATES = SKILL / "templates/component_tree"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, TEMPLATES / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check = _load("check_component_tree")
EXAMPLE = json.loads((TEMPLATES / "example.component_tree.json").read_text())


def _chart(tmp_path: Path, value: dict, charts=()) -> Path:
    root = tmp_path / "proj"
    folder = root / "agentic-assets" / "chart" / "tree"
    folder.mkdir(parents=True)
    (folder / "component_tree.json").write_text(json.dumps(value))
    for name in charts:
        other = root / "agentic-assets" / "chart" / name
        other.mkdir(parents=True)
        (other / "CHART.md").write_text(f"---\nname: {name}\nformat: component_tree\n---\n")
    return folder


def test_the_shipped_example_passes(tmp_path):
    result = check.check(_chart(tmp_path, EXAMPLE, charts=("product-catalog",)))
    assert result["ok"], result["errors"]
    assert not result["warnings"]


def test_a_cycle_an_unknown_part_and_a_look_field_are_errors(tmp_path):
    value = {"components": [
        {"id": "a", "label": "A", "contains": ["b"], "color": "red"},
        {"id": "b", "label": "B", "contains": ["a", "ghost"], "properties": [": nameless"], "ref": "nowhere"},
    ]}
    errors = " | ".join(check.check(_chart(tmp_path, value))["errors"])
    for expected in ("unknown field 'color'", "contains 'ghost'", "contains it back", "'name: type'", "ref 'nowhere'"):
        assert expected in errors


def test_the_html_copy_puts_each_part_in_its_column_and_loads_nothing(tmp_path):
    export = _load("export_html")
    folder = _chart(tmp_path, EXAMPLE)
    levels = export.levels(export.read(folder)["components"])
    assert (levels["money"], levels["line"], levels["order"]) == (1, 2, 3)  # a level is its deepest part + 1
    assert export.main([str(folder)]) == 0
    page = (folder / "tree.html").read_text()
    # A mark may LINK out (a doc page), but nothing is fetched: no remote src, stylesheet, url() or @import.
    assert not re.findall(r"""(?:src=|<link[^>]*href=|url\(|@import)\s*["']?https?:""", page)
    assert 'href="../product-catalog/product-catalog.html"' in page and "currency" in page
