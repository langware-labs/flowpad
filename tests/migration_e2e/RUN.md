# tests/migration_e2e - how to run

**What**: `test_machine_id_docker/` checks inside a Linux container that the machine id is cached and stays the same (stages M1-M8). Tier: DOCKER, no LLM. It has no pytest wrapper and is not wired into CI.

## Prerequisites
- docker, `uv`.

## Commands (repo root)
```bash
uv build --wheel
docker build -t flowpad-machine-id tests/migration_e2e/test_machine_id_docker
docker run --rm -v "$PWD/dist:/wheels:ro" flowpad-machine-id   # exit 0 = pass
```

## Pitfalls
- It installs the first `flowpad-*.whl` in `dist/`; keep only the wheel under test there.
