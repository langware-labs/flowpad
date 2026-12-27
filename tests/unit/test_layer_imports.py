"""The data-source layers (docs/data-management/data-source-layers.md): code imports only its own layer or a
lower one. ``layer_imports_up.json`` is the one recorded exception: the kind registration (``_kinds.py``) imports
the modules whose kinds it registers. That list may only shrink."""

import ast
import json
from functools import cache
from importlib.util import resolve_name
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ALLOWED = Path(__file__).with_name("layer_imports_up.json")

#: Directory, module family or file → layer. The longest prefix wins.
LAYERS = {
    "flow_sdk/schema/data_spec/": 1,
    "flow_sdk/sources/errors.py": 1,
    "flow_sdk/sources/values/": 1,
    "flow_sdk/sources/protocols.py": 1,
    "flow_sdk/dependencies/declared.py": 1,
    "flow_sdk/core/oauth/": 2,
    "flow_sdk/core/connections/": 2,
    "flow_sdk/builtin/credential.py": 3,
    "flow_sdk/builtin/credential_": 3,
    "flow_sdk/secrets/": 3,
    "flow_sdk/sources/": 4,
    "flow_sdk/builtin/data_source.py": 4,
    "flow_sdk/builtin/data_driver.py": 4,
    "flow_sdk/builtin/source_": 4,
    "flow_sdk/builtin/data_source_": 4,
    "flow_sdk/builtin/message_channel_routes.py": 4,
    "flow_sdk/ingest/": 4,
    "flow_sdk/stream_inbox/": 4,
    "flow_sdk/builtin/readiness.py": 5,
    "flow_sdk/builtin/project_setup.py": 6,
    "flow_sdk/core/setup/": 6,
    # The combined list and the cross-store audit are adapters above the six layers.
    "flow_sdk/builtin/connection_status.py": 7,
    "flow_sdk/builtin/credential_sweep.py": 7,
}


#: The tag layers (docs/tags.md, "The tag interface"), from the grammar up to the routes.
TAG_LAYERS = {
    "flow_sdk/tags/grammar.py": 1,
    "flow_sdk/tags/ontology.py": 2,
    "flow_sdk/tags/doc_text.py": 2,
    "flow_sdk/tags/definitions.py": 3,
    "flow_sdk/tags/": 4,
    "flow_sdk/core/entity/": 4,
    "flow_sdk/builtin/flow_message.py": 4,
    "flow_sdk/stream_inbox/message_tags.py": 4,
    "flow_sdk/stream_inbox/ground_truth.py": 4,
    "flow_sdk/tags/carriers.py": 5,
    "flow_sdk/stream_inbox/tag_carriers.py": 6,
    "flow_sdk/builtin/tag.py": 7,
    "flow_sdk/stream_inbox/classification.py": 8,
    "flow_sdk/app/actions/": 8,
    "flow_sdk/server/": 8,
    "flow_sdk/cli/": 8,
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
    hits = [p for p in layers if path.startswith(p)]
    return layers[max(hits, key=len)] if hits else 0


@cache
def sdk_modules() -> dict[str, str]:
    """Index modules and packages once, without importing them."""
    paths = (p.relative_to(ROOT).as_posix() for p in (ROOT / "flow_sdk").rglob("*.py"))
    return {path.removesuffix(".py").removesuffix("/__init__").replace("/", "."): path for path in paths}


def upward_imports(layers: dict[str, int] = LAYERS, *, layer: int | None = None) -> set[str]:
    modules = sdk_modules()
    sources = {layer} if layer is not None else range(1, max(layers.values()))
    found = set()
    for rel in modules.values():
        own = layer_of(rel, layers)
        if own not in sources:
            continue
        package = rel.rpartition("/")[0].replace("/", ".")
        for node in ast.walk(ast.parse((ROOT / rel).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                module = resolve_name("." * node.level + (node.module or ""), package)
                # ``from flow_sdk.builtin import tag`` imports the module, not a name of the package.
                inside = [f"{module}.{a.name}" for a in node.names]
                names = [name if name in modules else module for name in inside]
            else:
                continue
            for name in names:
                if name in modules and layer_of(modules[name], layers) > own:
                    found.add(f"{rel} -> {name}")
    return found


@pytest.mark.parametrize("layer", range(1, max(LAYERS.values())))
def test_no_new_import_reaches_a_higher_layer(layer):
    allowed = set(json.loads(ALLOWED.read_text())) if layer == 1 else set()
    found = upward_imports(layer=layer)
    new = sorted(found - allowed)
    assert not new, f"these import a higher layer; move the code down or the question up: {new}"
    stale = sorted(allowed - found)
    assert not stale, f"fixed — remove from layer_imports_up.json: {stale}"


def test_each_tag_layer_stands_only_on_the_ones_below():
    found = upward_imports(TAG_LAYERS)
    assert found == TAG_LAYERS_OLD, f"a tag layer imports one above it: {sorted(found ^ TAG_LAYERS_OLD)}"
