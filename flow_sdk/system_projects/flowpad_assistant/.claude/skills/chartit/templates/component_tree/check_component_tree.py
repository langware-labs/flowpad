"""Check a component-tree chart folder before it is shown.

Usage: python3 -I check_component_tree.py <chart folder> [<chart folder> ...]

Checks each folder's component_tree.json against chartit.component_tree: unique ids, known kinds and
statuses, every `contains` naming a component that exists, no component containing itself (directly or
through others), properties as `name: type`, every `ref` naming a chart in the same project, and no
unknown fields (the editor owns the look). Warns on a label past 32 characters, past 8 properties on one
component, and past 20 components. Prints one JSON line per folder and exits 1 when any folder has an
error. Standard library only.
"""

import importlib.util
import json
import sys
from pathlib import Path

# Mirrors the chartit.component_tree* data_schema kinds (schema/…/data_schema/chartit/) — keep them in step.
KINDS = {"value", "store", "spec", "driver", "runtime", "project"}
STATUSES = {"broken", "duplicate"}
FIELDS = {
    "chart": {"title", "levels", "kinds", "components"},
    "component": {"id", "label", "kind", "properties", "contains", "ref", "status", "note"},
}
MAX_LABEL, MAX_PROPS, MAX_COMPONENTS = 32, 8, 20

# The project and chart-name lookup are the flowchart check's own.
_spec = importlib.util.spec_from_file_location(
    "check_flowchart", Path(__file__).resolve().parents[1] / "flowchart" / "check_flowchart.py")
_flow = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_flow)


def _extra(kind: str, obj: dict, where: str, errors: list[str]) -> None:
    for key in sorted(set(obj) - FIELDS[kind]):
        errors.append(f"{where}: unknown field '{key}' (the editor owns the look)")


def check(folder: Path) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    try:
        data = json.loads((folder / "component_tree.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return {"chart": str(folder), "ok": False, "errors": [f"component_tree.json: {e}"], "warnings": []}
    if not isinstance(data, dict):
        return {"chart": str(folder), "ok": False, "errors": ["component_tree.json: not an object"], "warnings": []}
    _extra("chart", data, "chart", errors)

    comps: dict[str, dict] = {}
    for i, comp in enumerate(data.get("components") or []):
        where = f"components[{i}]"
        _extra("component", comp, where, errors)
        cid = comp.get("id")
        if not isinstance(cid, str) or not cid:
            errors.append(f"{where}: missing id")
            continue
        if cid in comps:
            errors.append(f"{where}: duplicate id '{cid}'")
            continue
        comps[cid] = comp
        if comp.get("kind", "value") not in KINDS:
            errors.append(f"{where}: kind must be one of {sorted(KINDS)}")
        if comp.get("status") and comp["status"] not in STATUSES:
            errors.append(f"{where}: status must be one of {sorted(STATUSES)}")
        label = comp.get("label")
        if not label:
            errors.append(f"{where}: missing label")
        elif len(label) > MAX_LABEL:
            warnings.append(f"{where}: label is {len(label)} characters — keep it short, move detail to `note`")
        props = comp.get("properties") or []
        for j, prop in enumerate(props):
            if not (isinstance(prop, str) and prop.partition(":")[0].strip()):
                errors.append(f"{where}.properties[{j}]: a property is 'name: type'")
        if len(props) > MAX_PROPS:
            warnings.append(f"{where}: {len(props)} properties — past {MAX_PROPS}, give it a `ref` to its own chart")

    for cid, comp in comps.items():
        for part in comp.get("contains") or []:
            if part not in comps:
                errors.append(f"component '{cid}': contains '{part}', which is no component")

    state: dict[str, int] = {}  # 1 = on the path, 2 = done

    def visit(cid: str) -> None:
        state[cid] = 1
        for part in comps[cid].get("contains") or []:
            if part not in comps:
                continue
            if state.get(part) == 1:
                errors.append(f"component '{cid}' contains '{part}', which contains it back")
            elif not state.get(part):
                visit(part)
        state[cid] = 2

    for cid in comps:
        if not state.get(cid):
            visit(cid)

    if len(comps) > MAX_COMPONENTS:
        warnings.append(f"{len(comps)} components — past {MAX_COMPONENTS}, split it: give a component a `ref`")
    refs = [comp["ref"] for comp in comps.values() if comp.get("ref")]
    if refs:
        known = _flow.chart_names(_flow.project_root(folder))
        for ref in refs:
            if ref not in known:
                errors.append(f"ref '{ref}' names no chart in the project")
    return {"chart": str(folder), "ok": not errors, "errors": errors, "warnings": warnings}


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    bad = False
    for arg in argv:
        result = check(Path(arg).resolve())
        print(json.dumps(result))
        bad = bad or not result["ok"]
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
