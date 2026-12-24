---
id: f7c1421b-66f2-4301-bf5c-0b07b3e3296e
title: 'A project never links the repository it sits in'
tags:
- breadcrumb.test.project_names_own_repository.rules
description: A project whose flow.json names itself, or the git repository it is a subfolder of, has nothing
  to link. Linking that repository nests projects and makes the project's own files read-only.
---

# A project never links the repository it sits in

> Ground truth. Proven on 2026-12-24 (FLOWPAD-2446). Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.project_names_own_repository.rules
sites:
  - rel_path: tests/unit/test_dependency_self.py
    line: 58
    note: FAILING? read this tag's rules before editing - never link the repository a project sits in
proven: 2026-12-24 · FLOWPAD-2446
statements:
  - text: A dependency on the project itself, or on the git repository it is a subfolder of, is `ready` with nothing linked.
  - text: Its `reason` says which of the two it is, and names the checked-out branch when `flow.json` asks for another.
  - text: The project's own identities are checked before "is it installed", because that check goes by the link.
  - text: A `file:` folder that is a Flowpad project around this one is `invalid`, and the other dependencies still link.
  - text: A plain folder above the project, with no `flow.json` or project manifest, links like any other.
```

## Expected behavior

`_resolve` (`flow_sdk/builtin/project_dependencies.py`) compares each dependency with `_own_identities`: the project's
folder, its id, its git repository, and that repository plus the project's own path. A match links nothing, and
`describe_own_match` words the reason. The content of the surrounding repository, and what its `flow.json` needs, is
not in the project's context.

## Why the repository is never linked

- **Projects do not nest.** When the repository's root has a `flow.json`, linking it creates a project around this one.
  That raises `NestedProjectError`, which stops the whole resolve.
- **The project's own files become a borrowed checkout.** Flowpad does not write into tracked files of a checkout it
  linked. On `990991a87`, which linked the repository, an edit to the project's own agent did not reach `agent.json`,
  and the next scan restored the old value. Without the link the edit is saved.

## Failure modes

- **"Missing packages" opens for the project's own repository.** An identity is missing from `_own_identities`.
- **An optional dependency on it keeps asking to be installed.** The own-identity check moved below the
  `not_installed` check.
- **`NestedProjectError` from `resolve`.** `would_nest_projects` no longer catches the folder above.
