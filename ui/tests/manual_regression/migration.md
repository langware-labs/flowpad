---
id: e6f8a4d2-9c1b-5e7a-b3d4-2f5e8a9c1d3b
---

# Migration runner

How the migration system works, so future migrations can be added confidently.

## Part 1 — How migrations work

### Two patterns

Pattern A — **standalone Python module**. Lives at
`flow_sdk/migrations/migration_<slug>.py`. Has its own `argparse`
(`--dry-run` / `--apply`) and is invoked manually:
```bash
uv run -m flow_sdk.migrations.migration_2026_05_consolidate_context_entities --apply
```
Does NOT auto-run at boot. Use for one-off ops migrations the user runs
once and never again.

Pattern B — **runner-discovered, auto-runs at every `flow start`**.
Resolved by `flow_sdk/migrations/runner.py:run_if_needed()`, which is
called from `_start_service` in `flow_cli.py:197`. Looks at the package
version (`flow_sdk._version.__version__`) and searches:

```
<flowpad_assistant>/migrations/<version>/scripts/migrate.py   ← Python script
<flowpad_assistant>/migrations/<version>/skill/SKILL.md       ← agent recipe
```

`<flowpad_assistant>` resolves via `flow_sdk.config.flowpad_assistant_project_root()`
→ uses `importlib.resources.files("flow_sdk")` so it points at whichever
`flow_sdk` package is installed in the active env. Override with the
`FLOWPAD_MIGRATIONS_ROOT` env var (used by the stress-matrix harness).

When both kinds exist for a version, **script runs first** (filesystem
prep), then agent recipe (semantic work).

### Status state machine

Status JSON at `<flow_home>/global/migrations/migration_<version>.json`.
States: `started → running → completed|error`. Atomic write via tempfile
+ `os.replace`. Sibling `migration_<version>.lock` via `filelock` is the
primary concurrency guard; pid-alive heuristic on the record is the
secondary orphan-retry guard.

Decision table (see `flow_sdk/migrations/status.py:decide_action`):

| On-disk state | pid alive | Decision |
|---|---|---|
| no file | — | RUN (first run) |
| `completed` | — | SKIP_COMPLETED |
| `started`/`running` | yes | SKIP_IN_FLIGHT |
| `started`/`running` | no | RUN (orphan retry) |
| `error` | — | RUN (best-effort retry) |

### Pattern-B script contract

A `scripts/migrate.py` must expose `run() -> None`. The runner imports it
via `importlib.util.spec_from_file_location` and calls `run()`. Exceptions
flip status to `error` and exit 1.

**Critical importlib trap** (we hit this earlier): the runner registers
the module in `sys.modules` BEFORE `exec_module`. Python 3.10's
`dataclasses` decorator resolves type annotations via
`sys.modules[cls.__module__]`; if the entry is missing it raises
`AttributeError: 'NoneType' object has no attribute '__dict__'` when a
module-level `@dataclass` runs. The runner handles this. **Don't change
the registration order** in `_drive_migration_script`.

The script gets:
- Full `flow_sdk.*` imports (it runs in-process with the CLI)
- The OS keychain (gate carefully — see "macOS keychain" pitfall below)
- The filesystem (the actual point of most migrations)
- `FLOW_HOME` env honored if set (use `os.environ.get("FLOW_HOME") or Path.home() / ".flow"`)

### Adding a new migration (Pattern B)

1. **Bump `flow_sdk/_version.py`** to whatever version this migration ships in.
2. **Create the dir** `<flowpad_assistant>/migrations/<new_version>/scripts/` and write `migrate.py` with a `run()` entry point.
3. **Idempotency is the script's responsibility** — the runner's per-version status file prevents re-running after `completed`, but a script that runs partially then crashes will be retried (orphan path). Design accordingly: marker files, `if dst.exists()` checks, etc.
4. **Add tests** under `tests/unit/test_migration_runner_scripts.py` (or extend `/tmp/test_e2e_pattern_b.py` style).
5. **For path checks, beware pre-existing-empty dirs.** `ServiceConfig.apply_desktop_config` (`flow_sdk/config.py:742`) eagerly mkdir's `settings.records_root` at flow_sdk import time. By the time your migration runs, dst paths like `instances/<name>/records/` already exist as empty dirs. Use `shutil.copytree(..., dirs_exist_ok=True)` and treat empty dst as "needs migration" — this is what 0.2.26's `migrate.py:_copy_dir` does after we hit this exact bug.

## Part 2 — Pitfalls + learnings (the hard-won knowledge)

### Migration silently skipped a pre-existing empty dst
Most consequential bug. Symptom: status JSON says `completed` but
records didn't land at the new path; legacy still has them.

**Root cause**: `flow_sdk/config.py:742` —
`settings.records_root.mkdir(parents=True, exist_ok=True)` runs inside
`ServiceConfig.apply_desktop_config`, which fires at flow_sdk import time
(pydantic model_validator). By the time `_start_service` calls
`migration_runner.run_if_needed()`, the dst path already exists as an
empty directory. `_copy_dir`'s naive `if dst.exists(): skip` then short-
circuited the actual copy.

**Fix** (already in `migrate.py`): treat empty dst as "needs migration"
and use `shutil.copytree(src, dst, dirs_exist_ok=True)`. Any future
script doing dir copies should follow the same pattern — the eager
mkdir is structural, not going away.

### macOS keychain dialogs in pytest
When pytest runs, it sets `PYTEST_CURRENT_TEST` per-test → resolver
returns `instance_name="test"`. Tests that reach `enable_secrets()`
(e.g. via `cloud_login._finalize_login`) hit `keyring.set_password(
"Flowpad.ai.sod_key", "test", ...)` on the real macOS keychain. If the
login keychain is in any unusual state, macOS pops the **catastrophic**
"Keychain Not Found" dialog (offers "Reset To Defaults" → wipes ALL
stored passwords).

**Fix**: `tests/pytest_plugin.py` (loaded by the repo-root `conftest.py`) registers a process-wide `_InMemoryKeyring`
backend at module top BEFORE any flow_sdk import. Also `enable_secrets()`
short-circuits when the consent marker already exists, so it never
re-hits the keychain after first consent. Both layers exist defensively;
don't remove either.

**If the dialog ever appears, always Cancel — never "Reset To Defaults".**

### `0.0s` migration duration is real
The migration is just file copies + small JSON writes; it finishes in
well under a second and rounds to `0.0` in the status JSON. Check
`.duration_seconds != null`, not `> 0`.

## Part 3 — Files involved

### Production code (in the wheel)

| File | What |
|---|---|
| `flow_sdk/_version.py` | Drives Pattern-B discovery. Bump to the version a migration ships in. |
| `flow_sdk/migrations/runner.py` | `run_if_needed()`, `_resolve_recipe()`, `_drive_migration_script()`, `_drive_migration` (agent path). |
| `flow_sdk/migrations/status.py` | `MigrationRecord`, status JSON serialization, `decide_action`. |
| `flow_sdk/system_projects/flowpad_assistant/migrations/0.2.26/scripts/migrate.py` | The actual consolidation migration. |

### Test infra

| File | What |
|---|---|
| `tests/pytest_plugin.py` | Registers `_InMemoryKeyring` backend at module top — keeps the OS keychain dialogs from ever firing. Loaded by the repo-root `conftest.py`. |
