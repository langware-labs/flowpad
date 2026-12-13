"""The ONE definition of what a long test spends when it does not care: token source and model.

A test whose subject is not the model takes these. A test that needs a particular provider, tier
or harness still names it itself, at its own call site.

* **Token source**: a public ``LLMEndpoint`` on the LOCAL hub at ``FLOWPAD_HUB_URL``, over a Vertex
  root. It is created once per run and reused by every test in the process.
* **Model**: ``google/gemini-4-neon`` -- every size resolves to it. Two workers need another model
  on the same root (``_MODEL_BY_WORKER``): opencode a fast one, Claude Code one of its own family.

The machine's own values live in the untracked ``.env.test.local`` at the repo root (or the
environment, which wins):

    FLOWPAD_TEST_VERTEX_BASE_URL=https://aiplatform.googleapis.com/v1/projects/<project>/locations/global
    FLOWPAD_TEST_VERTEX_SA_JSON=/abs/path/to/service-account.json
    FLOWPAD_TEST_LLM_MODEL=google/gemini-4-neon      # optional

With no Vertex root configured, or no local hub, ``default_endpoint()`` is ``""`` and a caller
falls back to what it did before (a provider key, or a skip).

Codex is the exception: it speaks the Responses wire, which the hub's Vertex adapter refuses
(400), so a Codex row keeps its own login.
"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlparse

_ENV_FILE = Path(__file__).resolve().parents[2] / ".env.test.local"
#: The hub opens a budget to the public only when it carries a money cap; Vertex itself has none here.
_COST_USD_TOTAL = 50.0
_OWNER = ("llm-default-owner@local.test", "owner-pw-1234")


def _setting(name: str, default: str = "") -> str:
    from dotenv import dotenv_values

    return os.environ.get(name) or dotenv_values(_ENV_FILE).get(name) or default


DEFAULT_MODEL = _setting("FLOWPAD_TEST_LLM_MODEL", "google/gemini-4-neon")
FAST_MODEL = _setting("FLOWPAD_TEST_LLM_FAST_MODEL", "google/gemini-3.5-flash-lite")
#: Claude Code cannot make a tool call on a Gemini model through the hub: Vertex refuses the
#: follow-up request (400, no thought signature). On the same Vertex root it runs its own family.
CLAUDE_MODEL = _setting("FLOWPAD_TEST_LLM_CLAUDE_MODEL", "anthropic/claude-haiku-5.5")
#: Workers the default model is not enough for. opencode's rows are budgeted for a fast model
#: (10 s a turn, two calls each).
_MODEL_BY_WORKER = {"opencode": FAST_MODEL, "claude": CLAUDE_MODEL}
#: Budgets already created in this run, by model.
_ENDPOINTS: dict[str, str] = {}


def model_for(worker: str) -> str:
    """The model ``worker``'s rows run on."""
    return _MODEL_BY_WORKER.get(worker, DEFAULT_MODEL)


def _sizes(model: str) -> dict[str, str]:
    return dict.fromkeys(("sm", "md", "lg"), model)


def hub_url() -> str:
    """The local hub the default endpoint lives on, or ``""`` -- never a hub that is not this machine's."""
    from flow_sdk.utils.networking import is_loopback

    url = (os.environ.get("FLOWPAD_HUB_URL") or "").rstrip("/")
    return url if url and is_loopback(urlparse(url).hostname) else ""


def default_endpoint(model: str) -> str:
    """``llm_endpoint-<uuid>`` of the budget that answers with ``model``, created on first use.

    ``""`` when no Vertex root is configured. The hub, not the box, says which model a size means,
    so a second model is a second budget.
    """
    import httpx

    hub, base_url, sa_json = hub_url(), _setting("FLOWPAD_TEST_VERTEX_BASE_URL"), _setting("FLOWPAD_TEST_VERTEX_SA_JSON")
    if model in _ENDPOINTS:
        return _ENDPOINTS[model]
    if not (hub and base_url and sa_json and Path(sa_json).is_file()):
        return ""
    email, password = _OWNER
    try:
        with httpx.Client(base_url=f"{hub}/api/v1", timeout=30.0) as client:
            client.post("/signup", json={"name": "owner", "email": email, "password": password})
            login = client.post("/login/local", json={"email": email, "password": password})
            login.raise_for_status()
            client.headers["Authorization"] = f"Bearer {login.json()['data']['token']}"
            made = client.post(
                "/graph/llm_endpoint",
                json={"name": f"long-test {model}", "provider": "vertex", "base_url": base_url, "tiers": _sizes(model)},
            )
            made.raise_for_status()
            one = f"/graph/llm_endpoint/{made.json()['data']['id']}"
            client.post(f"{one}/credential", json={"key": Path(sa_json).read_text().strip()}).raise_for_status()
            client.put(one, json={"limits": {"cost_usd_total": _COST_USD_TOTAL}}).raise_for_status()
            client.post(f"{one}/public", json={"enabled": True}).raise_for_status()
    except httpx.HTTPError:
        return ""
    _ENDPOINTS[model] = f"llm_endpoint-{made.json()['data']['id']}"
    return _ENDPOINTS[model]


async def bind(worker: str, typeid: str, model: str) -> None:
    """Fund ``worker`` from ``typeid`` the way ``flow llm user use <id>`` does on a box that never signed in."""
    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import select_llm_source
    from flow_sdk.schema.data_spec.llm_source_spec import LLMSourceKind

    await select_llm_source(
        {
            "harness": worker,
            "kind": LLMSourceKind.ENDPOINT.value,
            "endpoint_typeid": typeid,
            "public": True,
            "hub_origin": hub_url(),
            # A signed-out box cannot list a public budget's sizes: say them here.
            "tiers": _sizes(model),
            "default_model": model,
        }
    )



def local_endpoint():
    """The same Vertex root as an ``LLMEndpoint`` of this process, with no hub in between; ``None`` when not configured.

    For a test that calls a model directly (a prompt op, a completion) rather than through a worker.
    """
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint

    base_url, sa_json = _setting("FLOWPAD_TEST_VERTEX_BASE_URL"), _setting("FLOWPAD_TEST_VERTEX_SA_JSON")
    if not (base_url and sa_json and Path(sa_json).is_file()):
        return None
    return LLMEndpoint(provider="vertex", api_key=Path(sa_json).read_text(), base_url=base_url, tiers=_sizes(DEFAULT_MODEL))


def fund_box(base: str, harness: str) -> bool:
    """Fund ``harness`` on the docker box whose backend answers at ``base``; ``False`` when not configured.

    The box's own route, the one ``flow llm user use <id>`` calls. A box reaches this machine's
    hub as ``host.docker.internal``.
    """
    import httpx

    from flow_sdk.schema.data_spec.llm_source_spec import LLMSourceKind

    model = model_for(harness)
    typeid = default_endpoint(model)
    if not typeid:
        return False
    hub = urlparse(hub_url())
    done = httpx.post(
        f"{base}/api/v1/graph/compute_node/@local/llm-endpoint/select",
        json={
            "harness": harness,
            "kind": LLMSourceKind.ENDPOINT.value,
            "endpoint_typeid": typeid,
            "public": True,
            "hub_origin": f"{hub.scheme}://host.docker.internal:{hub.port}",
            "tiers": _sizes(model),
            "default_model": model,
        },
        timeout=60,
    )
    assert done.status_code == 200, done.text[:400]
    return True
