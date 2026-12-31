---
id: d2bc12cb-44c1-451a-bf3c-89fc71d2d445
---
# LLM endpoints — snippets

An `LLMEndpoint` is one answer to "who pays for these tokens". There are three kinds
(`LLMEndpointKind`) and they differ only in where the credential lives:

| `kind` | Credential | Stored here? | Callable in-process? |
| --- | --- | --- | --- |
| `api_key` | a provider key in this machine's sod store, or the environment | yes, one row per key | yes |
| `hub` | this box's hub login — or nothing at all, for a **public** endpoint (§7); the hub swaps in the real provider key | no — a projection of a hub row | yes |
| `device` | a vendor CLI's own OAuth session, per harness | no — derived from `Capability` | no |

Both callable kinds expose the same four calls: `create_completion`, `create_embeddings`,
`list_models`, `probe`. A device endpoint raises `LLMNotInvocable` instead. Failures raise
(`flow_sdk.external_apis.llm.errors`) rather than answering an empty string, so "your key is
wrong" and "the model said nothing" are different things.

Pinned by `tests/unit/test_llm_endpoint_rows.py` and `tests/unit/test_llm_client.py`; the
live legs are `tests/long_tests/test_llm_endpoint_live.py`, which skip without a key.

The UI calls the collection **Token sources**, with separate **Device logins**, **API keys**,
and **Hub endpoints** sections. A source's availability is not a promise that every worker
can consume its API format.

Local provider credentials support Anthropic, OpenAI, OpenRouter and Vertex. Vertex currently
requires service-account JSON plus a project and location; raw Vertex API keys are explicitly
unsupported locally. Its direct completion API supports Gemini and Claude text, JSON and
streaming; its model list is a declared catalog, not live model discovery. Local limits and
filters are stored settings, not enforced budgets—the hub enforces budgets.

For `AgenticProcess`, local OpenRouter binds all five workers. Native local Vertex binds
Claude Code to Claude models using a private, short-lived credential file removed after the
turn. Native local Anthropic binds Claude Code; native local OpenAI binds Codex through
the Responses API. These bindings use the configured endpoint URL and isolate competing
authentication settings. A pinned unsupported source fails explicitly rather than falling back to the hub
or another credential.

## 1. From the environment, with no database

Name a provider and you have something callable. Nothing is saved, nothing is seeded, and
the key comes from `OPENROUTER_API_KEY` (then the process config) when the sod store holds
nothing.

```python
from flow_sdk.builtin.llm_endpoint import LLMEndpoint

llm = LLMEndpoint(provider="openrouter")          # kind=api_key, base_url and tiers filled in
vectors = await llm.create_embeddings(["a hot day in July", "a cold night in January"])
answer = await llm.create_completion("You answer in one word.", "Capital of France?")
```

The provider's dialect supplies the base URL and the `{sm, md, lg, embedding}` slugs, so
neither has to be spelled out. Pass a key explicitly when you do not want the environment
consulted at all:

```python
llm = LLMEndpoint(provider="openai", api_key="sk-…")   # never stored, never dumped, never shared
```

## 2. Store a key and get its row

The row is the durable half; the key itself stays in the encrypted sod store and the row
only names it. `by_provider` does both: it stores the key when one is given, then finds or
mints the row — idempotent by lookup on the secret's name.

```python
from flow_sdk.builtin.llm_endpoint import LLMEndpoint, LLMEndpointConfig
from flow_sdk.flowpad_types.enums.lm_provider_enums import LMApiProvider

endpoint = await LLMEndpoint.by_provider(LMApiProvider.OPENROUTER, key="sk-or-…")
same = await LLMEndpoint.by_provider(LMApiProvider.OPENROUTER)      # stored now: same row, no key needed
assert endpoint.secret_name == "lm_api.openrouter"

tuned = await LLMEndpoint.by_provider(                              # change one tier, keep the rest
    LMApiProvider.OPENROUTER, config=LLMEndpointConfig(tiers={"sm": "z-ai/glm-4.7-flash"})
)
```

With no `key` and nothing stored it raises `LLMNoCredential`; the environment variable is not
adopted, because a worker spawn never reads it.

Pin a process to the row and that key pays for it, whatever the box or project default is —
which is how a harness with no login of its own (`opencode`, `deepagents`) is made to run:

```python
from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.flowpad_types.enums import WorkerType

result = await AgenticProcess.run(
    "Reply with the single word pong.",
    worker_type=WorkerType.OPENCODE,
    llm_endpoint_typeid=str(endpoint.typeid),
)
```

`by_provider` is `set_lm_api` followed by `ensure_for_secret`; to look a row up without minting:

```python
same = await LLMEndpoint.find_by_secret("lm_api.openrouter")   # None when nothing is stored yet
```

`find_by_secret` is a query, not an id derived from the name. That is deliberate: a lookup
converges on the row that already exists, including rows minted before any naming rule, and
it keeps the id from encoding a fact about the thing it names.

## 3. List what can fund this box

```python
from flow_sdk.builtin.llm_endpoint import LLMEndpoint
from flow_sdk.instance_settings.llm_endpoint import fetch_hub_llm_endpoints

local = await LLMEndpoint.key_endpoints()    # {secret_name: endpoint}, keys on this machine
hub = await fetch_hub_llm_endpoints()        # budgets the hub offers
```

`fetch_hub_llm_endpoints` answers `[]` when logged out or unreachable, and serves a 30-second
memo — a picker that cannot reach the hub should show nothing, not fail the screen it sits on.
A **public** endpoint (§7) is never in this listing, signed in or not: it is spendable by people
who hold nothing on it, so a box learns of one only from the id it was given.

Both are Python-side reads. `llm_endpoint` is not API-visible yet, so a local key endpoint has
no live entity query behind it; the frontend gets these through the funding status action.

## 4. What a harness will actually use

The resolver names the ONE source that pays for a harness and explains why the others do not. By
default that is the harness's own login; a source a person picked for the project (until Flowpad
restarts), one the machine was set up with, or a project's pin takes its place. **A source is never
switched without consent:** when the named one stops working there is no answer (`None`), the spawn is
refused with that source's reason, and nothing else is spent until someone picks it.

```python
from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import (
    list_llm_candidates,
    resolve_box_llm_endpoint,
)

funded = await resolve_box_llm_endpoint("claude")    # None: nothing may pay right now
for endpoint, verdict in await list_llm_candidates("claude"):
    print(endpoint.kind, endpoint.provider, verdict.eligible, verdict.reason)
```

A candidate is a pair: the endpoint, and this harness's verdict on it. They travel together
because a verdict names an endpoint and mirrors none of its fields, so rendering a row or
funding a spawn needs both; take `verdict` alone when that is all you want.

## 5. Completions

An explicit request/session `model` wins. Otherwise text generation uses the endpoint's
`default_model`, then the nearest upstream declaration on the first resolved chain path,
then `sm`. A default can be `sm`, `md`, `lg` or a concrete model ID; `null` clears the
override and restores inheritance. Inherited sizes resolve against the consuming endpoint's
effective tiers. A missing or invalid default fails rather than choosing another model;
an explicit valid model can still run. Embeddings, catalogs and credential probes do not
use this text-generation default.

The Vibe picker calls this **Default**. A new worker launch reads fresh hub
model metadata and freezes its binding for that launch without persisting the derived
choice as `cli_config.model`. Global model-size preferences do not override endpoint
defaults. Device logins delegate to the worker unless a size or model was
requested. Selecting Default (`na`) bypasses a saved device size for that session.

```python
endpoint = await LLMEndpoint.ensure_for_secret("openrouter")   # the key stored in §2
reply = await endpoint.create_completion(
    "You answer with a single digit.",
    "What is four minus one?",
    model=endpoint.tiers["sm"],
)

system, user = "Answer as JSON.", 'Give {"answer": 3}.'
data = await endpoint.create_completion(system, user, json_reply=True)   # parsed, fences stripped
async for chunk in await endpoint.create_completion(system, user, stream=True):
    print(chunk, end="")
```

## 6. Embeddings, catalogs and probes

```python
texts = ["a hot day in July", "a cold night in January"]
vectors = await endpoint.create_embeddings(texts)          # one vector per text, in order
models = await endpoint.list_models(embeddings_only=True)  # OpenRouter filters server-side
result = await endpoint.probe()                            # {ok, status, message}; never raises
```

Batching is automatic at 2048 inputs per request. Anthropic has no embeddings API, so it
raises `LLMNotSupported` rather than failing at the transport.

```python
from flow_sdk.external_apis.llm.errors import LLMAuthError, LLMNoCredential, LLMRateLimited

try:
    await endpoint.create_embeddings(texts)
except LLMNoCredential:
    ...   # nothing stored and nothing in the environment
except LLMAuthError:
    ...   # the provider rejected the key
except LLMRateLimited:
    ...   # throttled, or the hub budget is spent
```

## 7. A public endpoint: run on a machine that never logged in

A hub endpoint can be opened to **whoever holds its id**. That is what lets a foreign machine —
a colleague's laptop, a CI box, a container — run agents on your budget with no account, no
key and no login. Two commands, on a box with nothing but `pip install flowpad` — not even a
harness CLI:

```bash
flow llm user use <endpoint-id> --hub https://<your hub>    # --hub defaults to this box's hub
flow process start "hi"
```

`flow process start` runs one headless turn in the CLI's own process (no Flowpad server), prints
`running agentic process <id>…` on stderr and the agent's messages on stdout as they land (whole
messages, not tokens), and exits with the turn's code — 0 when it answered. With no `--worker` it
runs the selected harness when that CLI is installed, else `deepagents`, the worker that ships
inside the wheel. `--model` picks the slug; `--workdir` where it works (a fresh temp dir by
default). It refuses to run beside a live backend of the same instance.

The same turn from Python, with a harness CLI installed:

```bash
flow llm user use <endpoint-id> --hub https://<your hub>
python agentic_process_snippet.py
```

```python
"""Ask a headless agent one question, on a machine that has never logged in to anything.

The whole setup is the command before this one -- ``flow llm user use <public-endpoint-id>`` --
which points the box at a PUBLIC hub ``LLMEndpoint``. Nothing here names a budget, a key or a
hub: the process is funded by whatever the box resolves, exactly as on a signed-in machine.
"""

import asyncio
import os
import tempfile

from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process.status_predicates import is_turn_busy
from flow_sdk.flowpad_types.enums import WorkerType
from flow_sdk.instance_settings.llm_endpoint import get_hub_llm_endpoint
from flow_sdk.transcript_analyzer.worker_status import WorkerStatus

PROMPT = 'Reply with exactly the single word "pong" and nothing else.'


async def main() -> None:
    process = await AgenticProcess(
        worker_type=WorkerType.CLAUDE_CODE,
        workdir=tempfile.mkdtemp(),
        # A public endpoint publishes no size map to an anonymous box (FLOWPAD-2318 refuses an asked size the budget
        # does not declare), so LOGINLESS_MODEL may name the model the endpoint serves; default stays the size.
        cli_config={"model": os.environ.get("LOGINLESS_MODEL") or "sm", "permission_mode": "bypassPermissions"},
        pty_mode=False,  # print mode: one spawn, one turn, then done
        visible=False,
        load_flowpad_assistant=False,
    ).save()
    try:
        result = await process.prompt(PROMPT)
        if getattr(result, "status", None) == "FAIL":
            raise RuntimeError("prompt was refused")
        # ``prompt()`` returning is the turn STARTING. The answer is in the history once the
        # turn is no longer busy.
        while True:
            fresh = await AgenticProcess.get_by_id(process.id) or process
            status = fresh.fetch_worker_status()
            if not is_turn_busy(fresh, status):
                if status in (WorkerStatus.ERROR, WorkerStatus.INTERRUPTED, WorkerStatus.INACTIVE, WorkerStatus.API_TIMEOUT):
                    raise RuntimeError(f"turn did not succeed: {status}")
                history = fresh.driver.load_history(fresh)
                if status == WorkerStatus.COMPLETE:
                    if not _last_answer(history or []):
                        raise RuntimeError("completed turn has no assistant answer")
                    break
            await asyncio.sleep(2.0)
        bound = get_hub_llm_endpoint()
        actual_source = fresh.resolved_llm_endpoint_typeid
        if not actual_source or (bound is not None and actual_source != bound.endpoint_typeid):
            raise RuntimeError("turn used a different or unproven endpoint")
        answer = _last_answer(history)
        if "pong" not in answer.lower():
            raise RuntimeError("assistant did not supply the expected answer")
        print(answer)
    finally:
        await process.exit()


def _last_answer(history: list) -> str:
    """The last thing the assistant SAID -- its ``chat`` elements, not its reasoning."""
    for item in reversed(history):
        attributes = item.attributes or {}
        if attributes.get("role") == "assistant" and attributes.get("element-type") == "chat":
            return str(item.flow_value).strip()
    return ""


if __name__ == "__main__":
    asyncio.run(main())
```

Every harness is proven the same way: `SCRIPT=worker_matrix.py tests/loginless_e2e/run.sh` runs
claude, codex, copilot and opencode against three cheap open-weight models (Kimi K2.5, GLM 4.7
Flash, Qwen3 Coder 30B) after the same single bind.

Pinned by `tests/long_tests/test_loginless_in_docker.py`, which runs exactly those two commands
in a clean container (`tests/loginless_e2e/`) holding no hub key, no provider key and no
`FLOWPAD_HUB_URL`; the resolver and binding rules are pinned by
`tests/unit/test_llm_source_resolution.py` and `tests/unit/test_hub_llm_endpoint.py`. The script itself
also runs as written on any box with an LLM source of its own — `tests/long_tests/test_llm_endpoints_script.py`.

The admin's half is four hub calls (`tests/loginless_e2e/make_public_endpoint.py`) — create a
root, give it a provider key, **cap it in money**, open it:

```bash
POST /api/v1/graph/llm_endpoint                   {"name": "demo", "provider": "openrouter"}
POST /api/v1/graph/llm_endpoint/<id>/credential   {"key": "sk-or-..."}
PUT  /api/v1/graph/llm_endpoint/<id>              {"limits": {"cost_usd_total": 5.0}}
POST /api/v1/graph/llm_endpoint/<id>/public       {"enabled": true}      # false closes it again
```

What to know before handing an id out:

* **The id is the credential.** Anyone who sees it can spend the budget until its limit trips.
  Treat it like an API key; `{"enabled": false}` revokes every holder at once.
* **The cost limit is the whole defence**, so the hub refuses `public` without one. Spend is
  metered per endpoint, never per caller — there is no caller to meter. Budget for the harness,
  not the prompt: one `pong` from Claude Code is ~60k cache-write tokens (about $0.08 on haiku).
* **An anonymous caller may `invoke`, list `models` and read `model-config`** — not read the endpoint,
  its usage or its chain, and a public endpoint appears in no listing, so ids cannot be enumerated.
  `GET /api/v1/graph/llm_endpoint/<id>/model-config` returns only `endpoint_typeid`, effective
  `tiers`, the endpoint's own `default_model`, and concrete `effective_default_model`
  (null when unavailable). The response contains no credentials or upstream identities.
* **Pick the hosts, not just the model.** OpenRouter serves one slug from several hosts, and one
  bad host is an intermittent failure in every harness at once: Novita answered
  `qwen/qwen3-coder-30b-a3b-instruct` with an empty completion for about a third of requests, which
  surfaces as a finished turn with nothing said. `PUT {"filters": {"providers_ignore": ["Novita"]}}`
  routes the budget around it for everyone who spends it; `make_public_endpoint.py` sets it.
* **`public` is an admin action, not a field.** A `PUT {"public": true}` is ignored, and a
  sandbox key is refused: the budget must not be openable by the thing that spends it.
* On the box, a public binding is a hub endpoint that is eligible **without** a hub login
  (`flow llm list` shows it as `public endpoint`); `flow llm test <n>` spends one real token
  through it, and `flow llm user clear` drops it. A box that later signs in keeps it — a public
  endpoint is in nobody's listing, so its absence there is not a reason to drop the binding.

## Gotchas

* **A device endpoint is not callable.** `client()` raises `LLMNotInvocable`. Those are
  credentials for a terminal, not for an API client — the backend can never spend one.
* **Only `api_key` endpoints have rows.** `save()` refuses the other two: a hub endpoint is
  the hub's row and a device login is the CLI's session, so a local copy could only drift.
* **Only `hub` endpoints can be shared.** Sharing hands somebody a budget on the hub; a key
  on this machine is not one.
* **The embedding dimension is part of the model.** Changing `tiers["embedding"]` on an
  endpoint something already indexed against means a full re-embed, not an incremental one.
* **Hub model metadata is authoritative.** Failed metadata reads are not unset defaults.
  An older hub without `model-config` can still serve an explicit concrete model, but
  omitted-model or tier-based launches require that action. Malformed, unauthorized or
  unreachable metadata does not trigger a guessed provider default.
