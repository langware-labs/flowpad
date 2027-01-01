---
id: e92516ce-366b-4d28-a686-dcbf127d21fa
title: A deploy that commits takes every change except the secrets
tags:
- breadcrumb.test.deploy_commits_no_secrets.rules
description: Commit-and-deploy lists changes file by file, keeps .env files out, names
  a nested repository instead of committing it, and pushes exactly the listed paths.
---
# A deploy that commits takes every change except the secrets

> Ground truth. Fixed in FLOWPAD-2433 (a35680c9a), 2026-12-20. Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.deploy_commits_no_secrets.rules
sites:
  - rel_path: "tests/unit/assets/test_hub_repo_sync_git_native.py"
    line: 219
    note: "FAILING? read this tag's rules before changing what a deploy commits or how git status is read"
proven: '2026-12-20 · FLOWPAD-2433'
statements:
  - text: "Changes are listed file by file, so an .env inside a new folder stays out of the commit."
    about: ["flow_sdk/assets/hub_repo_sync.py:509"]
  - text: "The listed paths are committed as literal names; work someone else staged is left alone."
    about: ["flow_sdk/builtin/faas/git_repo.py:1426"]
  - text: "A repository inside the project is refused by name, before anything is committed."
    about: ["flow_sdk/builtin/project.py:2688"]
```

## Expected behavior

Launch with uncommitted work commits every change that may travel, pushes it, then deploys. A secret file is never committed. When git refuses, the deploy stops with git's own reason.

## Internals

- **One listing.** `paths_to_commit` also decides what the dialog shows as uncommitted, so the count and the commit agree.
- **Renames are two paths.** The listing runs with `--no-renames`, so the old name is removed in the same commit.

## Failure modes

- An `.env` reaches the remote: git listed a new folder as one path (`x/`) and the folder was committed whole.
- The machine gets an empty folder: a nested repository was committed as a link.
