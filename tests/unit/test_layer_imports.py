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


#: The tag layers (docs/tags.md, "The tag interface"), from the grammar up to the routes.
TAG_LAYERS = {
    "flow_sdk/tags/grammar.py": 1,
    "flow_sdk/tags/ontology.py": 2, "flow_sdk/tags/doc_text.py": 2,
    "flow_sdk/tags/definitions.py": 3,
    "flow_sdk/tags/": 4, "flow_sdk/core/entity/": 4, "flow_sdk/builtin/flow_message.py": 4,
    "flow_sdk/stream_inbox/message_tags.py": 4, "flow_sdk/stream_inbox/ground_truth.py": 4,
    "flow_sdk/tags/carriers.py": 5,
    "flow_sdk/stream_inbox/tag_carriers.py": 6,
    "flow_sdk/builtin/tag.py": 7,
    "flow_sdk/stream_inbox/classification.py": 8, "flow_sdk/app/actions/": 8, "flow_sdk/server/": 8, "flow_sdk/cli/": 8,
}


#: What these files imported from above before tags had layers, none of it about tags. May only shrink.
TAG_LAYERS_OLD = {
    "flow_sdk/builtin/flow_message.py -> flow_sdk.app.actions.flow_message_action",
    "flow_sdk/builtin/flow_message.py -> flow_sdk.server.page_state",
    "flow_sdk/core/entity/entity_model.py -> flow_sdk.cli.auth.credentials",
    "flow_sdk/stream_inbox/message_tags.py -> flow_sdk.cli.app_config",
    "flow_sdk/tags/ws_forward.py -> flow_sdk.app.actions.watch_registry",
    "flow_sdk/tags/ws_forward.py -> flow_sdk.server.routes.websocket",
}


def layer_of(path: str, layers: dict[str, int]) -> int:
    hits = [p for p in layers if path == p or (p.endswith("/") and path.startswith(p))]
    return layers[max(hits, key=len)] if hits else 0


def module_path(module: str) -> str:
    base = module.replace(".", "/")
    return f"{base}.py" if (ROOT / f"{base}.py").is_file() else f"{base}/"


def upward_imports(layers: dict[str, int] = LAYERS) -> set[str]:
    found = set()
    for file in sorted((ROOT / "flow_sdk").rglob("*.py")):
        rel = file.relative_to(ROOT).as_posix()
        if not (own := layer_of(rel, layers)):
            continue
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
            if isinstance(node, ast.ImportFrom) and node.module and not node.level:
                # ``from flow_sdk.builtin import tag`` imports the module, not a name of the package.
                inside = [f"{node.module}.{a.name}" for a in node.names]
                names = [name if module_path(name).endswith(".py") else node.module for name in inside]
            for name in names:
                if name.startswith("flow_sdk.") and layer_of(module_path(name), layers) > own:
                    found.add(f"{rel} -> {name}")
    return found


def test_no_new_import_reaches_a_higher_layer():
    allowed = set(json.loads(ALLOWED.read_text()))
    new = sorted(upward_imports() - allowed)
    assert not new, f"these import a higher layer; move the code down or the question up: {new}"


def test_each_tag_layer_stands_only_on_the_ones_below():
    found = upward_imports(TAG_LAYERS)
    assert found == TAG_LAYERS_OLD, f"a tag layer imports one above it: {sorted(found ^ TAG_LAYERS_OLD)}"


def test_the_list_of_upward_imports_only_shrinks():
    stale = sorted(set(json.loads(ALLOWED.read_text())) - upward_imports())
    assert not stale, f"fixed — remove from layer_imports_up.json: {stale}"
