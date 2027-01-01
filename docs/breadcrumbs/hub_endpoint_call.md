---
id: 20f1e5d1-aca0-46ff-a5d5-803102327013
title: A hub budget call names the real endpoint, its own hub, and that hub's key
tags:
- breadcrumb.test.hub_endpoint_call.rules
description: A call through a hub LLM endpoint uses the endpoint's real id and the
  hub its binding names; the login key signs it only on the hub that issued it, another
  hub gets PUBLIC_ENDPOINT_TOKEN.
---
# A hub budget call names the real endpoint, its own hub, and that hub's key

> Ground truth. Fixed in FLOWPAD-2424 (PR #935), 2026-12-16. Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.hub_endpoint_call.rules
sites:
  - rel_path: "tests/unit/test_box_llm_skips_providers_without_a_dialect.py"
    line: 57
    note: "FAILING? read this tag's rules before touching which endpoint a prompt op picks or which key signs a hub call"
proven: '2026-12-16 · FLOWPAD-2424'
statements:
  - text: The hub login key signs a call only when the call goes to the hub that issued it.
    about: ["flow_sdk/cli/auth/hub_login.py:69", "flow_sdk/builtin/llm_endpoint.py:427"]
  - text: A public endpoint on another hub is signed with PUBLIC_ENDPOINT_TOKEN, also on a signed-in box.
    about: ["flow_sdk/builtin/llm_endpoint.py:427"]
  - text: A hub endpoint known only by its typeid keeps that real id; only a key that is not a typeid gets a projected one.
    about: ["flow_sdk/builtin/agentic_process/cli_drivers/llm_source.py:93"]
  - text: The invoke URL asks hub_origin for this endpoint, so a public binding's own hub answers before FLOWPAD_HUB_URL.
    about: ["flow_sdk/builtin/llm_endpoint.py:550", "flow_sdk/instance_settings/llm_endpoint.py:205"]
  - text: A prompt op picks a hub endpoint only when this process can resolve its key and its URL.
    about: ["flow_sdk/core/compute_op/runner.py:1331"]
```

## Expected behavior

Signed in to hub A, after `flow llm user use <id> --hub https://hub-b.example`, a prompt op or a worker spends that
public budget on hub B. Hub B receives the placeholder and never hub A's login key. Calls to hub A are still signed
with the login.

## Internals

- **One check, three callers.** `hub_key_issued_by(url)` compares the hub that issued the key with the hub the call
  goes to. `LLMEndpoint.resolve_api_key` asks it for the in-process client and for a worker spawn
  (`binding_for_candidate` in `cli_drivers/api_auth.py` passes the URL it will use). `_hub_key_if_bound` in
  `flow_sdk/cli/auth/lm_api_keys.py` asks it for the FLOWPAD key probe and model list.
- **Who issued the key.** A stored login carries its hub. A `cloud_api_key`, and a login stored before its hub was
  recorded, belong to the hub this instance points at.
- **One hub, two addresses.** `FLOWPAD_HUB_WEB_URL` gives the own hub a browser origin, and invoke URLs are built on
  it. Both origins count as the own hub.
- **The real id.** `_hub_stub` once minted a projected UUID for a budget it knew only by typeid, and the hub refused
  the call with `403 target_not_found`.

## Failure modes

- The login key reaches a hub that did not issue it: someone resolved the key without the destination.
- `403 target_not_found` on a budget that exists: the stub lost the real id.
- "no credential available" on a private endpoint of the own hub: the issuing hub and `FLOWPAD_HUB_URL` differ.
