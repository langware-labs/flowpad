---
id: 71f0235f-83c3-4b4e-9264-9354eac84e27
title: Plain-shell terminal process isolation
tags:
- breadcrumb.test.plain_shell_process.rules
description: Plain-shell InteractiveTerminal panels in TerminalPool must use only
  their explicit process prop and never fall back to global dataContext.agenticProcess.
---
# Plain-shell terminal process isolation

> Ground truth. Proven by RCA on 2026-12-20. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.plain_shell_process.rules
sites:
  - rel_path: "ui/tests/unit/terminal-plain-shell-ignores-context-process.test.tsx"
    line: 110
    note: "FAILING? read this tag's rules before editing — InteractiveTerminal must only use its explicit process prop, never dataContext.agenticProcess"
```

## Expected behavior

A plain-shell terminal tab (`tab.target_type === 'shell'`) and any other shell-only `InteractiveTerminal` host (such as `WebappTerminalPanel`'s Run Shell) renders only its shell terminal — never a `SimpleChatPane`, never a `ProcessToolbar`, and never transcript or `/input-dir` requests for an unrelated `AgenticProcess`.

## Internals

- `TerminalPool` (`ui/src/components/terminal/TerminalPool.tsx`) keeps mounted `TerminalPanel` instances stacked in the DOM and switches tabs by toggling `data-active`, `z-index`, and `visibility: hidden`.
- `TerminalPanel` (`ui/src/components/terminal/TerminalPanel.tsx:409-417`) explicitly passes `process={isProcess ? (activeProcess ?? undefined) : undefined}` to `InteractiveTerminal`. Plain-shell tabs deliberately pass `process={undefined}`.
- `WebappTerminalPanel` (`ui/src/components/webapp-viewer/webapp-terminal-panel.tsx:37-42`) mounts `InteractiveTerminal` without a `process` prop for its plain Run Shell tab.
- During navigation from a plain-shell tab back to an `agentic_process` tab, `loadProcess()` (`ui/src/routes/loaders/load-process.ts:195-200`) writes `ContextEntitiesEnum.CurrentProcessTypeId` to global `dataContext` inside the route loader **before** React Router commits the new URL to `currentDock`.
- `InteractiveTerminal` (`ui/src/components/terminal/interactive-terminal/InteractiveTerminal.tsx:203`) must derive `suppliedProcess` strictly from `propProcess` (`const suppliedProcess = propProcess;`), never from `useContext().agenticProcess`.

## Invariants

1. `InteractiveTerminal` owns process binding exclusively through its explicit `process` prop. Every production caller that wants an `AgenticProcess` passes it explicitly.
2. Global `dataContext.agenticProcess` (`CurrentProcessTypeId`) must never leak into a plain-shell `InteractiveTerminal` panel in `TerminalPool`.
3. A plain-shell panel (`[data-session-id="shell-<id>"]`) must never mount `[data-testid="simple-chat-overlay"]` or `[data-testid="process-toolbar"]`, either while active or while hidden behind another tab.

## Failure modes

If `InteractiveTerminal` falls back to `useContext().agenticProcess` when `propProcess` is `undefined`:

1. Navigating from a plain-shell tab to a chat tab triggers `loadProcess()` → `dataContext.setContextEntityTypeId(CurrentProcessTypeId, ...)` before React Router flips `currentDock`.
2. Every mounted plain-shell panel in `TerminalPool` adopts the incoming `AgenticProcess` while still `data-active="true"`, mounts `<div data-testid="simple-chat-overlay" data-shown="true"><SimpleChatPane>` and `ProcessToolbar`, and fires duplicate `/transcript/prompts` requests.
3. Once React Router commits the new URL milliseconds later, `TerminalPool` hides the plain-shell panel with `visibility: hidden` (keeping it DOM-connected) and raises the real `agentic_process` panel to `z-index: 1`. Any locator or user interaction that resolved onto the outgoing panel's rogue chat DOM (as in `ui/tests/manual_regression/links/command_links_all_modes.md.ts`) gets intercepted by the real panel and then stalls on `element is not visible` until timeout.
