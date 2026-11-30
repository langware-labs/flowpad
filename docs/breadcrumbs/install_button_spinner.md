---
id: 0b8b15c9-cbe2-475f-93ca-f8cc383aa276
title: Only the clicked install button spins
tags:
- breadcrumb.test.install_button_spinner.rules
description: A received copy's review offers Install in project and Install global. While one installs, only that button shows the spinner; the other only disables.
---
# Only the clicked install button spins

> Ground truth. Proven by the fix f53ca289d (FLOWPAD-2374, 2026-11-18): the bound test fails with the old shared `busy` spinner and passes with `spinning`. Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.install_button_spinner.rules
sites:
  - rel_path: "ui/tests/unit/asset-install-actions-spinner.test.tsx"
    line: 22
    note: "FAILING? read this tag's rules before touching AssetInstallActions' busyAction or ScopeButton's spinner"
proven: '2026-11-18' · FLOWPAD-2374
statements:
  - text: Only the button whose action is in flight shows the spinner.
  - text: Every other install button is disabled while any action runs.
```

## Expected behavior

A person opens the review of a received copy (`transfer_mode: copy`) and clicks Install global. Install global
shows a spinner; Install in project is disabled and shows its own icon, not a spinner.

## Internals

`ui/src/components/conversation/asset-review/AssetInstallActions.tsx`:

* `busyAction` (an `InstallAction`, or null) is the action in flight. `busy = busyAction != null` disables every
  button.
* `ScopeButton` takes `busy` (disable) and `spinning` (`busyAction === <its own action>`) separately; the spinner
  reads `spinning` only.
* Uninstall sets `busyAction` to the installed scope, the only button that shows Uninstall.

## Invariants

* Disabling and spinning are two different facts: one says "something runs", the other "this runs".

## Failure modes

* **Before the fix:** one `busy` flag drove both, so both install buttons spun at once.
