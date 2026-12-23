"""The data-source layers (docs/data-management/data-source-layers.md): code imports only its own layer or a
lower one. ``layer_imports_up.json`` is the one recorded exception: the kind registration (``_kinds.py``) imports
the modules whose kinds it registers. That list may only shrink."""

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALLOWED = Path(__file__).with_name("layer_imports_up.json")

#: Path prefix → layer, the longest prefix wins.
LAYERS = {
    "flow_sdk/schema/data_spec/": 1, "flow_sdk/sources/errors.py": 1, "flow_sdk/sources/values/": 1,
    "flow_sdk/sources/protocols.py": 1, "flow_sdk/dependencies/declared.py": 1,
    "flow_sdk/core/oauth/": 2, "flow_sdk/core/connections/": 2,
    "flow_sdk/builtin/credential_service.py": 3, "flow_sdk/builtin/credential_resolver.py": 3,
    "flow_sdk/builtin/credential_store.py": 3, "flow_sdk/secrets/": 3,
    "flow_sdk/sources/": 4, "flow_sdk/builtin/data_source.py": 4, "flow_sdk/builtin/data_driver.py": 4,
    "flow_sdk/builtin/source_requirements.py": 4, "flow_sdk/builtin/source_setup_steps.py": 4,
    "flow_sdk/builtin/source_messaging.py": 4, "flow_sdk/builtin/source_routing.py": 4,
    "flow_sdk/ingest/": 4, "flow_sdk/stream_inbox/": 4,
    "flow_sdk/builtin/readiness.py": 5,
    "flow_sdk/builtin/project_setup.py": 6, "flow_sdk/core/setup/": 6,
}


def layer_of(path: str) -> int:
    hits = [p for p in LAYERS if path == p or (p.endswith("/") and path.startswith(p))]
    return LAYERS[max(hits, key=len)] if hits else 0


def module_path(module: str) -> str:
    base = module.replace(".", "/")
    return f"{base}.py" if (ROOT / f"{base}.py").is_file() else f"{base}/"


def upward_imports() -> set[str]:
    found = set()
    for file in sorted((ROOT / "flow_sdk").rglob("*.py")):
        rel = file.relative_to(ROOT).as_posix()
        if not (own := layer_of(rel)):
            continue
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else (
                [node.module] if isinstance(node, ast.ImportFrom) and node.module and not node.level else [])
            for name in names:
                if name.startswith("flow_sdk.") and layer_of(module_path(name)) > own:
                    found.add(f"{rel} -> {name}")
    return found


def test_no_new_import_reaches_a_higher_layer():
    allowed = set(json.loads(ALLOWED.read_text()))
    new = sorted(upward_imports() - allowed)
    assert not new, f"these import a higher layer; move the code down or the question up: {new}"


def test_the_list_of_upward_imports_only_shrinks():
    stale = sorted(set(json.loads(ALLOWED.read_text())) - upward_imports())
    assert not stale, f"fixed — remove from layer_imports_up.json: {stale}"
