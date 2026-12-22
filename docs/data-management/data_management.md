---
id: ef79f995-4e72-444b-b9d9-8473f2e95da4
title: Data management
tags:
- data_management
- data_management.truth
- data_management.shapes
- data_management.assets
- data_management.datasets
- data_management.records
- data_management.runs
- data_management.scope
- data_management.workers
- data_management.setup
description: Where the Flow SDK keeps each kind of data, in what shape, and what is
  the same for every scope and worker.
version: 12
---
# Data management

> Statements by the owner. Do not edit without the owner's approval.

Captured from the code and the docs as they are today (`langit capture`). A blue statement is proposed: it is not decided until the owner accepts it.

```statements
tag: data_management.truth
statements:
  - text: New statement
    basis: stated
  - text: "There are 3 layers of data: System of record, Disk records, local db index"
    basis: stated
  - text: System of record is outside of flowpad and considered the source of truth
    basis: stated
  - text: Disk records can be local
    basis: stated
  - text: Disk is the source of truth; the database is an index that can be deleted and rebuilt from disk without data loss.
    basis: proposed
    issues:
      - 'flow_sdk/builtin/data_source.py:238 keeps a data source''s allowed senders, blocked senders (240), status (272) and cursor (302) with persist=Persist.FALSE: they are in the database only.'
      - The types marked db_only=True have no disk copy at all (flow_sdk/schema/type_info/source_item_type_info.py:24, data_source_type_info.py:51, browser_tab_type_info.py, tab_type_info.py); a source item's read and starred marks (flow_sdk/builtin/source_item.py:284) exist only in the database.
    about:
      - docs/CLAUDE.md
      - flow_sdk/api/api_types/api_field.py:55
  - text: All of an instance's state lives under ~/.flow/instances/<name>/, reached only through get_instance_settings().
    basis: proposed
    issues:
      - Prod's user documents and user-scope assets are in the real home folder, ~/docs and ~/agentic-assets (flow_sdk/instance_settings/base_settings.py:356).
      - A worker's own folders (~/.claude/skills) are under the real home for every instance (flow_sdk/instance_settings/base_settings.py:589).
    about:
      - docs/data-management/folder-layout.md
      - flow_sdk/instance_settings/base_settings.py
  - text: State that only one machine cares about lives in that machine's instance folder and is never read from or written to git.
    basis: proposed
    issues:
      - flow_sdk/core/webapp/handling.py:128 rewrites the fixed and not_fixed counters inside the app's setup/webapp_handlings.json, a file in the project's git.
      - flow_sdk/core/webapp/handling.py:156 calls setup/logs/errors.jsonl instance-local and gitignored, but it is written inside the app's folder and flow_sdk/core/webapp has no code that writes an ignore rule.
      - docs/data-management/index.md.json is tracked in git and holds this machine's absolute path in vault_root.
    about:
      - flow_sdk/project_device_state.py
      - flow_sdk/builtin/trigger.py
```

```statements
tag: data_management.shapes
statements:
  - text: Every shape that travels is a value of a DataSpec schema, named by a kind.
    basis: proposed
    issues:
      - A process's context_data is dict[str, Any] (flow_sdk/builtin/agentic_process/agentic_process.py:923); it carries io_instructions, output_value and asset_projections with no schema.
      - A project's device state is an untyped dict in device_state.json (flow_sdk/project_device_state.py:27).
      - flow_sdk/datasets/stores.py:135 reads flow.json's data_store key from a raw dict; FlowJsonSpec (flow_sdk/schema/data_spec/flow_json_spec.py:298) does not declare it.
    about:
      - CLAUDE.md
      - flow_sdk/schema/data_spec/spec.py
```

```statements
tag: data_management.assets
depends_on:
  - data_management.truth
  - data_management.shapes
statements:
  - text: A native asset is a folder agentic-assets/<family>/<name>/ in its scope's root, and its main document is a value of the family's AssetDocumentSpec schema.
    basis: proposed
    about:
      - flow_sdk/assets/placement.py:145
      - CLAUDE.md
  - text: For every asset the schema is the file, the FSRecord holds internal metadata, and the Entity row is the index to query.
    basis: proposed
    about:
      - CLAUDE.md
      - docs/CLAUDE.md
  - text: 'The type declares where an asset''s id lives: the markdown frontmatter, the JSON root, an identity sidecar, or derived from the path.'
    basis: proposed
    about:
      - docs/CLAUDE.md
      - docs/data-management/asset-capsules.md
```

```statements
tag: data_management.datasets
depends_on:
  - data_management.assets
statements:
  - text: A dataset's folder in git holds its manifest and schemas only; its rows live in the instance's data store, never in git.
    basis: proposed
    issues:
      - 'A project that declares no ns gets a store keyed by a digest of its folder path (flow_sdk/datasets/stores.py:183): a moved or re-cloned project no longer finds its rows.'
    about:
      - flow_sdk/datasets/stores.py:15
      - docs/data-management/dataset-stores.md
  - text: Rows are read and written by key through the store, never as files by hand.
    basis: proposed
    about:
      - flow_sdk/datasets/stores.py
      - flow_sdk/system_projects/flowpad_assistant/.claude/skills/data-management/SKILL.md
```

```statements
tag: data_management.records
depends_on:
  - data_management.truth
statements:
  - text: A record's shadow folder is <records_root>/<type>/<id>/ and holds metadata.json plus at most one .hash sentinel; there is no other layout.
    basis: proposed
    issues:
      - A process's shadow folder also holds execution/ (flow_sdk/graph_workflow_manager/manager.py:81) and prompt_queue.json (flow_sdk/builtin/agentic_process/agentic_process.py:3136).
      - flow_sdk/fs_store/fs_record.py:82 adds a second index marker, <token>.content, beside the .hash.
    about:
      - docs/CLAUDE.md
      - flow_sdk/fs_store/fs_record.py
  - text: Data that belongs to one record and is not its metadata lives in records_data/<type>/<id>/.
    basis: proposed
    issues:
      - A project's device state is in <instance>/projects/<id>/device_state.json (flow_sdk/project_device_state.py:24), while its setup status uses the record data folder (flow_sdk/core/project_status/__init__.py:63).
      - A deployment's script is in <instance>/deployments/ (flow_sdk/builtin/deployment_process.py:64).
    about:
      - flow_sdk/fs_store/record_paths.py:91
```

```statements
tag: data_management.runs
depends_on:
  - data_management.records
  - data_management.shapes
statements:
  - text: A run's folder is execution/ under its process record, with input, output and assets.
    basis: proposed
    about:
      - flow_sdk/graph_workflow_manager/manager.py:78
      - flow_sdk/builtin/agentic_process/process_io.py:36
      - flow_sdk/builtin/agentic_process/process_assets.py
  - text: A run's input is a DataSpec value saved as a folder into execution/input; its output is declared by an output_spec, written by the worker into execution/output, and loaded back as the answer's value.
    basis: proposed
    issues:
      - 'The session recap declares no output: flow_sdk/builtin/agentic_process/recap_run.py:132 parses the reply text, and :137 deletes the run.'
    about:
      - flow_sdk/builtin/agentic_process/process_io.py:143
      - flow_sdk/builtin/agentic_process/process_io.py:207
  - text: Each output file is registered as an Artifact generated by its run.
    basis: proposed
    about:
      - flow_sdk/builtin/agentic_process/process_io.py:174
  - text: The newest 200 run records are kept, a run holding a file its session made in the last 30 days is not counted, and the durable copy of an output is the one its caller saves.
    basis: proposed
    about:
      - flow_sdk/fs_store/operations/record_retention.py:17
      - flow_sdk/fs_store/operations/record_retention.py:58
  - text: A durable call's record is one file, records_data/compute_op/<id>/calls/<call_id>.json.
    basis: proposed
    about:
      - flow_sdk/builtin/compute_op.py:290
      - flow_sdk/core/compute_op/durable.py
  - text: A run works in its project's folder; a run with no project works in a scratch folder of its instance.
    basis: proposed
    issues:
      - A headless turn with no folder works in a system temp folder (flow_sdk/core/headless_turn.py:47).
      - A compute op's scratch is a system temp folder (flow_sdk/core/compute_op/runner.py:1047, :1381).
    about:
      - flow_sdk/builtin/agentic_process/recap_run.py:20
      - flow_sdk/builtin/remote_worker_session.py:86
      - flow_sdk/app/actions/flow_message_action.py:5283
```

```statements
tag: data_management.scope
depends_on:
  - data_management.assets
statements:
  - text: An asset is placed in one of two scopes, user or project; system is a read-only tag and never a write destination.
    basis: proposed
    about:
      - flow_sdk/assets/placement.py:67
  - text: 'User scope is in no project and not in git; its repo assets belong to one instance: prod''s are in ~/agentic-assets, another instance''s in its own folder.'
    basis: proposed
    issues:
      - User-scope skills and subagents are in the worker's folders under the real home (~/.claude/skills) for every instance, so every instance shares them (flow_sdk/instance_settings/base_settings.py:589).
    about:
      - flow_sdk/instance_settings/base_settings.py:587
```

```statements
tag: data_management.workers
depends_on:
  - data_management.assets
  - data_management.runs
statements:
  - text: Everything under agentic-assets, a run's folder, its typed input and output, and call records are the same for every worker.
    basis: proposed
    about:
      - flow_sdk/assets/placement.py:145
      - flow_sdk/builtin/agentic_process/process_io.py
  - text: What a worker reads in its own format is a mirror in that worker's dot-folder, and one table maps a worker to its folder.
    basis: proposed
    issues:
      - The table maps copilot to .github (flow_sdk/assets/placement.py:86), but the copilot driver reads user skills from its own home and ~/.agents/skills (flow_sdk/builtin/agentic_process/cli_drivers/copilot/driver.py:466).
      - flow_sdk/assets/instruction_projection.py:32 writes CLAUDE.md into every run's assets, whichever worker runs it.
      - Skills attached to a process are refused for a worker with no skills folder (flow_sdk/builtin/agentic_process/process_assets.py:563).
      - 'Worker names are spelled two ways: WorkerType in flow_sdk/flowpad_types/enums/worker_enums.py:4 (claude_code) and in flow_sdk/builtin/worker_history.py:99 (claude).'
    about:
      - flow_sdk/assets/placement.py:82
```

```statements
tag: data_management.setup
depends_on:
  - data_management.truth
  - data_management.records
statements:
  - text: What fixed a web app's failure is a typed handling in the app's setup/webapp_handlings.json, added through one command and matched by code before any agent runs.
    basis: proposed
    about:
      - flow_sdk/core/webapp/handling.py:1
  - text: 'The state of a setup run is in its record''s data folder: a wizard''s run, an app''s lifecycle, a project''s status.'
    basis: proposed
    about:
      - flow_sdk/core/wizard/state.py:63
      - flow_sdk/core/webapp/record.py:37
      - flow_sdk/core/project_status/__init__.py:63
```

