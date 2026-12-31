---
title: Server cold boot budget
tags: [breadcrumb.test.server_cold_boot.rules]
description: Pre-bind startup of flow_sdk.server.run must answer /health/status well under 10s with zero event-loop stalls.
---
# Server cold boot budget

> Ground truth. Proven by RCA on 2026-12-31. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.server_cold_boot.rules
sites:
  - rel_path: "tests/long_tests/test_server_cold_boot.py"
    line: 34
    note: "FAILING? keep flow_sdk.server.run cold boot under 10s with zero loop_stall before editing"
  - rel_path: "tests/unit/test_capabilities/test_env_probe_stays_light.py"
    line: 44
    note: "FAILING? keep capabilities/__init__.py lazy so env_probe stays stdlib-light"
```

## Expected behavior

A fresh ``python -m flow_sdk.server.run`` process must bind its HTTP port and answer ``GET /health/status`` with HTTP 200 under the 10s health-check budget (measured ~7.8–8.0s) with zero ``[loop_stall]`` warnings during startup. ``GET /api/v1/graph/bootstrap`` must still return the full populated ``types`` payload on first request without stalling the event loop.

## Internals

- ``flow_sdk/server/run.py`` imports ``flow_sdk.core.capabilities.env_probe`` (a stdlib-only module) before importing ``flow_sdk.server.app``. Keeping ``flow_sdk/core/__init__.py`` and ``flow_sdk/core/capabilities/__init__.py`` lazy (PEP 562 ``__getattr__``) and building ``_DEFAULT_REGISTRY`` lazily in ``flow_sdk/core/capabilities/registry.py:get_capability_registry`` prevents ``env_probe`` and early imports from pulling in ``DataSpec`` / ``core.entity`` / ``fastapi`` and spending ~1s building capability specs eagerly.
- Deferring heavy optional runtime imports that are unused during server startup — ``webauthn`` in ``flow_sdk/core/compute/access_key_verify.py`` (and replacing ``bytes_to_base64url`` with stdlib ``base64.urlsafe_b64encode`` in ``flow_sdk/core/compute/device_keys.py``) and ``aiohttp`` in ``flow_sdk/server/reporters/http_reporter.py`` — removes ~1s of pre-Uvicorn import work.
- ``flow_sdk/server/app.py:_on_server_startup`` runs inside FastAPI's pre-bind lifespan before Uvicorn opens the listening socket. Calling ``await initialize_bootstrap()`` there synchronously ran ``flow_sdk/core/schema.py:build_all_type_payloads()`` (129x ``model_json_schema(mode="serialization")``, ~3.8s CPU) on the event loop, firing ``flow_sdk/server/loop_stall_watchdog.py`` on every boot.
- ``flow_sdk/server/routes/bootstrap.py:get_bootstrap_info`` already lazily calls ``initialize_bootstrap()`` on cache miss; offloading ``build_all_type_payloads()`` via ``asyncio.to_thread`` inside ``initialize_bootstrap()`` keeps the event loop stall-free on first bootstrap as well.
- ``flow_sdk/builtin/tag.py:seed_system_tags`` upserts the 67 shipped system tags inside a single ``write_transaction()`` after one ``Tag.get_all()`` read instead of 134 sequential SQLite transactions (~650ms -> ~340ms).
- ``flow_sdk/migrations/migration_2026_09_place_settings.py:lift`` and ``flow_sdk/builtin/data_source_sweeps.py:migrate_list_configs`` check whether any ``DataSource`` rows exist before calling ``DRIVERS.items()`` (which imports every shipped data driver).
- Detached background warmers in ``_on_server_startup`` (old-record cleanup, notification scanner, PTY parked reaper, capability discovery, CLI update check, MCP reconcile, PTY recovery, transcript cache warm, installed channels load, cloud WS listener, remote control worker, keep-alive/session-expiry loops, stream inbox catch-up, system content index, app-ready signal) are spawned at the end of ``_on_server_startup`` so they do not contend with synchronous pre-bind steps before Uvicorn binds the port.

## Invariants

- Never synchronously run ``initialize_bootstrap()`` or ``build_all_type_payloads()`` on the event loop inside ``_on_server_startup()``.
- ``flow_sdk/core/__init__.py`` and ``flow_sdk/core/capabilities/__init__.py`` must not eagerly import ``core.entity``, ``.registry``, ``.models``, or ``.summary`` on package import.
- ``flow_sdk/core/capabilities/registry.py`` must not call ``_build_default_registry()`` at module import time.
- ``_run_boot_lifts()`` must still run alone before any background task or listener is started (pinned by ``tests/unit/test_boot_lifts_run_alone.py``).

## Failure modes

- Running ``build_all_type_payloads()`` synchronously on the event loop during ``_on_server_startup()`` adds ~3.8s CPU to every boot (pushing cold boot to ~14–16s, or >30s under concurrent load) and triggers ``loop_stall_watchdog`` to emit stack traces on stderr. Under load (>7s stall), two ~38 KB lifespan stack dumps overflow Linux's 64 KB pipe buffer in callers that spawn ``flow_sdk.server.run`` with undrained ``stderr=subprocess.PIPE``, deadlocking the server before ``/health/status`` can answer.
- Eagerly importing ``capabilities.registry`` or ``webauthn`` at module import time inflates pre-Uvicorn import CPU and erodes headroom under the 10s ``test_connect_agent_setup`` budget.
