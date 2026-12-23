---
id: ef79f995-4e72-444b-b9d9-8473f2e95da4
title: Data management
description: What in the Flow SDK breaks the data rules today. The rules themselves are in flow-drops.
version: 12
---
# Data management: the Flow SDK against the rules

The data rules are statements in the **flow-drops** project, each written once there, with its status. Add or change a rule there, never here.

| Rules | Doc in flow-drops |
|---|---|
| Data layers, shapes | `drops/core/docs/data-management/arch.md` |
| Where data lives and for how long | `drops/core/docs/data-management/storage.md` |
| Datasets and their rows | `drops/core/docs/data-management/data_driver.md` |
| Kinds, types and ids | `drops/core/docs/ontology/management.md` |

Below, for each rule that came from this project: what breaks it in today's code, and the files it is about. A rule with nothing under "Breaks it today" has no known violation.

## `data_management.truth`

**Rule 4: “Disk is the source of truth; the database is…”**

Breaks it today:

- flow_sdk/builtin/data_source.py:238 keeps a data source's allowed senders, blocked senders (240), status (272) and cursor (302) with persist=Persist.FALSE: they are in the database only.
- The types marked db_only=True have no disk copy at all (flow_sdk/schema/type_info/source_item_type_info.py:24, data_source_type_info.py:51, browser_tab_type_info.py, tab_type_info.py); a source item's read and starred marks (flow_sdk/builtin/source_item.py:284) exist only in the database.

Files: `docs/CLAUDE.md`, `flow_sdk/api/api_types/api_field.py:55`

## `data_management.instance`

**Rule 1: “All of an instance's state lives under ~/.flow/instances/<name>/, reached…”**

Breaks it today:

- Prod's user documents and user-scope assets are in the real home folder, ~/docs and ~/agentic-assets (flow_sdk/instance_settings/base_settings.py:356).
- A worker's own folders (~/.claude/skills) are under the real home for every instance (flow_sdk/instance_settings/base_settings.py:589).

Files: `docs/data-management/folder-layout.md`, `flow_sdk/instance_settings/base_settings.py`

**Rule 2: “State that only one machine cares about lives in…”**

Breaks it today:

- flow_sdk/core/webapp/handling.py:128 rewrites the fixed and not_fixed counters inside the app's setup/webapp_handlings.json, a file in the project's git.
- flow_sdk/core/webapp/handling.py:156 calls setup/logs/errors.jsonl instance-local and gitignored, but it is written inside the app's folder and flow_sdk/core/webapp has no code that writes an ignore rule.
- docs/data-management/index.md.json is tracked in git and holds this machine's absolute path in vault_root.

Files: `flow_sdk/project_device_state.py`, `flow_sdk/builtin/trigger.py`

## `data_management.shapes`

**Rule 1: “Every shape that travels is a value of a…”**

Breaks it today:

- A process's context_data is dict[str, Any] (flow_sdk/builtin/agentic_process/agentic_process.py:923); it carries io_instructions, output_value and asset_projections with no schema.
- A project's device state is an untyped dict in device_state.json (flow_sdk/project_device_state.py:27).
- flow_sdk/datasets/stores.py:135 reads flow.json's data_store key from a raw dict; FlowJsonSpec (flow_sdk/schema/data_spec/flow_json_spec.py:298) does not declare it.

Files: `CLAUDE.md`, `flow_sdk/schema/data_spec/spec.py`

## `data_management.assets`

**Rule 1: “A native asset is a folder agentic-assets/<family>/<name>/ in its…”**

Files: `flow_sdk/assets/placement.py:145`, `CLAUDE.md`

**Rule 2: “For every asset the schema is the file, the…”**

Files: `CLAUDE.md`, `docs/CLAUDE.md`

## `data_management.asset_id`

**Rule 1: “The type declares where an asset's id lives: the…”**

Files: `docs/CLAUDE.md`, `docs/data-management/asset-capsules.md`

## `data_management.datasets`

**Rule 1: “A dataset's folder in git holds its manifest and…”**

Breaks it today:

- A project that declares no ns gets a store keyed by a digest of its folder path (flow_sdk/datasets/stores.py:183): a moved or re-cloned project no longer finds its rows.

Files: `flow_sdk/datasets/stores.py:15`, `docs/data-management/dataset-stores.md`

**Rule 2: “Rows are read and written by key through the…”**

Files: `flow_sdk/datasets/stores.py`, `flow_sdk/system_projects/flowpad_assistant/.claude/skills/data-management/SKILL.md`

## `data_management.records`

**Rule 1: “A record's shadow folder is <records_root>/<type>/<id>/ and holds metadata.json…”**

Breaks it today:

- A process's shadow folder also holds execution/ (flow_sdk/graph_workflow_manager/manager.py:81) and prompt_queue.json (flow_sdk/builtin/agentic_process/agentic_process.py:3136).
- flow_sdk/fs_store/fs_record.py:82 adds a second index marker, <token>.content, beside the .hash.

Files: `docs/CLAUDE.md`, `flow_sdk/fs_store/fs_record.py`

**Rule 2: “Data that belongs to one record and is not…”**

Breaks it today:

- A project's device state is in <instance>/projects/<id>/device_state.json (flow_sdk/project_device_state.py:24), while its setup status uses the record data folder (flow_sdk/core/project_status/__init__.py:63).
- A deployment's script is in <instance>/deployments/ (flow_sdk/builtin/deployment_process.py:64).

Files: `flow_sdk/fs_store/record_paths.py:91`

## `data_management.runs`

**Rule 1: “A run's folder is execution/ under its process record,…”**

Files: `flow_sdk/graph_workflow_manager/manager.py:78`, `flow_sdk/builtin/agentic_process/process_io.py:36`, `flow_sdk/builtin/agentic_process/process_assets.py`

**Rule 2: “A run's input is a DataSpec value saved as…”**

Breaks it today:

- The session recap declares no output: flow_sdk/builtin/agentic_process/recap_run.py:132 parses the reply text, and :137 deletes the run.

Files: `flow_sdk/builtin/agentic_process/process_io.py:143`, `flow_sdk/builtin/agentic_process/process_io.py:207`

**Rule 3: “Each output file is registered as an Artifact generated…”**

Files: `flow_sdk/builtin/agentic_process/process_io.py:174`

**Rule 4: “The newest 200 run records are kept, a run…”**

Files: `flow_sdk/fs_store/operations/record_retention.py:17`, `flow_sdk/fs_store/operations/record_retention.py:58`

**Rule 5: “A durable call's record is one file, records_data/compute_op/<id>/calls/<call_id>.json.…”**

Files: `flow_sdk/builtin/compute_op.py:290`, `flow_sdk/core/compute_op/durable.py`

**Rule 6: “A run works in its project's folder; a run…”**

Breaks it today:

- A headless turn with no folder works in a system temp folder (flow_sdk/core/headless_turn.py:47).
- A compute op's scratch is a system temp folder (flow_sdk/core/compute_op/runner.py:1047, :1381).

Files: `flow_sdk/builtin/agentic_process/recap_run.py:20`, `flow_sdk/builtin/remote_worker_session.py:86`, `flow_sdk/app/actions/flow_message_action.py:5283`

## `data_management.scope`

**Rule 1: “An asset is placed in one of two scopes,…”**

Files: `flow_sdk/assets/placement.py:67`

**Rule 2: “User scope is in no project and not in…”**

Breaks it today:

- User-scope skills and subagents are in the worker's folders under the real home (~/.claude/skills) for every instance, so every instance shares them (flow_sdk/instance_settings/base_settings.py:589).

Files: `flow_sdk/instance_settings/base_settings.py:587`

## `data_management.workers`

**Rule 1: “Everything under agentic-assets, a run's folder, its typed input…”**

Files: `flow_sdk/assets/placement.py:145`, `flow_sdk/builtin/agentic_process/process_io.py`

**Rule 2: “What a worker reads in its own format is…”**

Breaks it today:

- The table maps copilot to .github (flow_sdk/assets/placement.py:86), but the copilot driver reads user skills from its own home and ~/.agents/skills (flow_sdk/builtin/agentic_process/cli_drivers/copilot/driver.py:466).
- flow_sdk/assets/instruction_projection.py:32 writes CLAUDE.md into every run's assets, whichever worker runs it.
- Skills attached to a process are refused for a worker with no skills folder (flow_sdk/builtin/agentic_process/process_assets.py:563).
- Worker names are spelled two ways: WorkerType in flow_sdk/flowpad_types/enums/worker_enums.py:4 (claude_code) and in flow_sdk/builtin/worker_history.py:99 (claude).

Files: `flow_sdk/assets/placement.py:82`

## `data_management.setup`

**Rule 1: “What fixed a web app's failure is a typed…”**

Files: `flow_sdk/core/webapp/handling.py:1`

**Rule 2: “The state of a setup run is in its…”**

Files: `flow_sdk/core/wizard/state.py:63`, `flow_sdk/core/webapp/record.py:37`, `flow_sdk/core/project_status/__init__.py:63`
