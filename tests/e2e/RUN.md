# tests/e2e - how to run

**What**: NOT a pytest folder (nothing here is collected as `test_*.py`). It holds two helpers that `tests/long_tests` import and that can also be run by hand against a disposable instance. The Playwright specs for deployments, channels and setup wizards live in `ui/tests/e2e`.

| File | Purpose |
|---|---|
| `mock_worker_backend.py` | real backend whose agent turns use `MockDriver` (answers `Mock reply: <prompt>`), no model needed |
| `channel_doubles.py` | one process hosting every message-channel double + a control API (`/channels`, `/deliver`, `/react`, `/sent`) |

## Prerequisites
- A launched disposable instance: `scripts/instance_ctl.sh launch <name>` (gives `.env.<name>.local`, backend 600X, frontend 500X).
- Hub reachable (`FLOWPAD_HUB_URL`, e.g. a local hub) for anything needing a cloud mailbox/login.
- `uv sync`.

## Commands (repo root; ports are examples)
```bash
set -a; source .env.<name>.local; set +a; uv run python tests/e2e/mock_worker_backend.py   # after stopping just that instance's backend
FLOW_INSTANCE=<name> FLOWPAD_HUB_URL=<hub> uv run python tests/e2e/channel_doubles.py --backend http://localhost:<be port> [--channels whatsapp,slack]
```

## Env vars
`FLOW_INSTANCE`, `FLOWPAD_HUB_URL`.

## Pitfalls
- Never run against prod; use a disposable instance. The scripts write real entities.
- The mock backend must replace the launcher's backend (same ports); backends do not hot-reload, so restart after code changes.
- Do not `pkill -f run_hub` from the shell running these.

## Time
Seconds to start; they run until stopped.
