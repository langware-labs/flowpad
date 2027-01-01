"""Provider, size and effort defaults for long tests.

Use the local Hub's public Vertex endpoint when available. Codex needs its device
login because Vertex does not support the Responses API. Without a local endpoint,
OpenCode and Deep Agents need an OpenRouter key. Other workers use device login.

Environment variables take precedence over the repo's untracked ``.env.test.local``.

    FLOWPAD_TEST_VERTEX_BASE_URL=https://aiplatform.googleapis.com/v1/projects/<project>/locations/global
    FLOWPAD_TEST_VERTEX_SA_JSON=/abs/path/to/service-account.json
    FLOWPAD_TEST_LLM_MODEL=google/gemini-4-neon      # optional

TIER POLICY
Use sm where the provider maps it, and low effort where supported. The device CLI
chooses when it has no size mapping. Tests of reasoning behaviour may override
the tier if measured results warrant it (see test_markdown_index and test_docs_browse_skill).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from flow_sdk.builtin.agentic_process.model_tiers import CLAUDE_MODEL_TIERS, ModelTier, is_model_tier
from flow_sdk.flowpad_types.vendors import vendor_for
from flow_sdk.schema.data_spec.llm_source_spec import LLMSourceKind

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
_DEFAULT_SIZE = ModelTier.SM.value
#: Budgets already created in this run, by model.
_ENDPOINTS: dict[tuple[str, str], str] = {}


def model_for(worker: str) -> str:
    """The model ``worker``'s rows run on."""
    return _MODEL_BY_WORKER.get(worker, DEFAULT_MODEL)


def _sizes(model: str) -> dict[str, str]:
    return dict.fromkeys((tier.value for tier in ModelTier), model)


@dataclass(frozen=True)
class WorkerTestDefaults:
    """All defaults are per launch. Merely requesting the fixture never provisions a budget."""

    worker: str
    provider: LLMSourceKind
    endpoint: str | None = None
    model: str | None = _DEFAULT_SIZE
    effort: str | None = None

    def cli_config(self, *, tiers: dict[str, str] | None = None, **overrides) -> dict:
        """Standalone CLI or createProcess context. Only Claude knows native size aliases."""
        config = {}
        mapped = (tiers or {}).get(self.model)
        needs_mapping = self.worker != "claude" and is_model_tier(self.model)
        if self.model and (not needs_mapping or (mapped and mapped != self.model)):
            config["model"] = self.model
        if self.effort:
            config["effort"] = self.effort
        return {**config, **overrides}

    async def process_kwargs(self, *, use_test_defaults=True, **kwargs) -> dict:
        """Supply the normal AgenticProcess fields without changing instance preferences."""
        if not use_test_defaults:
            return kwargs
        if "llm_endpoint_typeid" not in kwargs:
            kwargs = {**await self._source(), **kwargs}
        config = self.cli_config(tiers=kwargs.get("llm_endpoint_tiers"))
        config.update(kwargs.get("cli_config") or {})
        kwargs["cli_config"] = config
        return kwargs

    async def _source(self) -> dict:
        from flow_sdk.builtin.llm_endpoint import LLMEndpoint

        provider = self.provider
        if provider == LLMSourceKind.ENDPOINT:
            model = model_for(self.worker)
            if self.endpoint and self.worker == "opencode":
                model = os.environ.get("OPENCODE_TEST_LLM_MODEL") or model
            endpoint = self.endpoint or default_endpoint(model)
            if endpoint:
                return dict(llm_endpoint_typeid=endpoint, llm_endpoint_public=True, llm_endpoint_tiers=_sizes(model))
            provider = LLMSourceKind.API_KEY if self.worker in ("opencode", "deepagents") else LLMSourceKind.DEVICE
        if provider == LLMSourceKind.API_KEY:
            row = await _openrouter_endpoint(self.worker, _openrouter_key())
        else:
            row = await LLMEndpoint.find_device(self.worker) or LLMEndpoint.device_projection(self.worker)
        return dict(llm_endpoint_typeid=str(row.typeid), llm_endpoint_tiers=dict(row.tiers or {}))


def defaults_for(worker: object, *, model: str | None = _DEFAULT_SIZE) -> WorkerTestDefaults:
    name = vendor_for(worker).key
    chosen = os.environ.get("OPENCODE_TEST_LLM_ENDPOINT", "").strip() if name == "opencode" and hub_url() else ""
    return WorkerTestDefaults(
        worker=name,
        provider=LLMSourceKind.DEVICE if name == "codex" else LLMSourceKind.ENDPOINT,
        endpoint=chosen or None,
        model=model,
        effort="low" if name in ("claude", "codex", "copilot") else None,
    )


def claude_args() -> list[str]:
    """For the two smoke tests that invoke the raw vendor CLI."""
    config = defaults_for("claude").cli_config()
    args = []
    if model := config.get("model"):
        args.extend(["--model", CLAUDE_MODEL_TIERS.get(model, model)])
    if effort := config.get("effort"):
        args.extend(["--effort", effort])
    return args


async def process_kwargs(worker: object, **kwargs) -> dict:
    """The same process defaults for tests that choose their own worker."""
    return await defaults_for(worker).process_kwargs(**kwargs)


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

    hub = hub_url()
    if not hub:
        return ""
    if (hub, model) in _ENDPOINTS:
        return _ENDPOINTS[hub, model]
    base_url = _setting("FLOWPAD_TEST_VERTEX_BASE_URL")
    sa_json = _setting("FLOWPAD_TEST_VERTEX_SA_JSON")
    if not (base_url and sa_json and Path(sa_json).is_file()):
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
    _ENDPOINTS[hub, model] = f"llm_endpoint-{made.json()['data']['id']}"
    return _ENDPOINTS[hub, model]


async def bind(worker: str, typeid: str, model: str) -> None:
    """Fund ``worker`` from ``typeid`` the way ``flow llm user use <id>`` does on a box that never signed in."""
    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import select_llm_source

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


def _openrouter_key() -> str:
    import re

    key = os.environ.get("OPENROUTER_API_KEY", "")
    for env_file in (
        Path(__file__).resolve().parents[2] / ".env.local",
        Path(os.environ.get("FLOWPAD_MAIN_CHECKOUT", "")) / ".env.local",
    ):
        if not key and env_file.is_file():
            match = re.search(r"^\s*OPENROUTER_API_KEY\s*=(.+)$", env_file.read_text(), re.M)
            key = match.group(1).strip().strip("'\"") if match else ""
    return key


async def _openrouter_endpoint(worker: str, key: str):
    """Fallback for login-less workers. Never write a key to a developer's store."""
    import pytest

    from flow_sdk.builtin.llm_endpoint import LLMEndpoint
    from flow_sdk.instance_settings import SecretsNotEnabledError, get_instance_settings
    from flow_sdk.lm_api import LMApiProvider
    from tests.pytest_plugin import _TEST_RUN_ROOT

    if not key:
        pytest.skip(f"{worker}: no test endpoint or OPENROUTER_API_KEY")
    if not get_instance_settings().instance_dir.resolve().is_relative_to(_TEST_RUN_ROOT.resolve()):
        pytest.skip(f"{worker}: refusing to store a key outside the pytest sandbox")
    try:
        return await LLMEndpoint.by_provider(LMApiProvider.OPENROUTER, key=key)
    except (SecretsNotEnabledError, OSError) as exc:
        pytest.skip(f"{worker}: cannot use the test credential store ({type(exc).__name__})")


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
