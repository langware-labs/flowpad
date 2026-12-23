---
title: Plain shell panel never adopts global contextProcess
tags: [breadcrumb.test.plain_shell_process.rules]
description: InteractiveTerminal must bind only to its explicit propProcess so plain shell panels never adopt global CurrentProcessTypeId and mount duplicate SimpleChatPane overlays.
---
# Plain shell panel never adopts global contextProcess

> Ground truth. Proven by RCA on 2026-12-23. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.plain_shell_process.rules
sites:
  - rel_path: "ui/tests/unit/plain-shell-no-context-process.test.tsx"
    line: 108
    note: "FAILING? read this tag's rules before editing"
```

## Expected behavior

A plain shell tab (`/dock/shell/shell-<S>`) and any non-agent terminal (such as `WebappTerminalPanel`) renders only its shell terminal. It must never bind to an `AgenticProcess` or mount `[data-testid="simple-chat-overlay"]` / `SimpleChatPane`, even while the user navigates from that shell tab to a headless agent process (`/dock/vibe/agentic_process-<P>` or `/dock/shell/agentic_process-<P>`).

## Internals

- `ui/src/components/terminal/TerminalPanel.tsx:413` passes `process={isProcess ? (activeProcess ?? undefined) : undefined}` to `<InteractiveTerminal>`. For a plain shell tab (`isProcess === false`), `propProcess` is intentionally `undefined`.
- `ui/src/components/webapp-viewer/webapp-terminal-panel.tsx:37` is the only other `<InteractiveTerminal>` caller and omits `process` for its Run Shell panel.
- `ui/src/routes/loaders/load-process.ts:195-200` writes `dataContext.setContextEntityTypeId(ContextEntitiesEnum.CurrentProcessTypeId, new TypeId(AgenticProcess.type, processId))` inside the React Router loader **before** React Router commits the URL transition and parks the previously active plain shell panel in `TerminalPool`.
- `ui/src/components/terminal/interactive-terminal/InteractiveTerminal.tsx:203` (`suppliedProcess`) must use `propProcess` directly — never falling back to `useContext().agenticProcess` (`contextProcess`).
- `ui/src/components/terminal/interactive-terminal/use-session-pane.ts` checks `hasProcess`, `isHeadless`, `showSimpleChat`, and `active` to schedule `requestAnimationFrame(() => setChatMounted(true))` and mount `[data-testid="simple-chat-overlay"]`.

## Invariants

1. `InteractiveTerminal` receives process ownership exclusively through its `process` prop (`const suppliedProcess = propProcess;`). Global `dataContext.agenticProcess` is never a fallback for a terminal panel that was not given a process.
2. Plain shell panels in `TerminalPool` remain process-less across route loader pre-commit writes to `CurrentProcessTypeId`.
3. Only the panel whose tab targets `agentic_process-<P>` mounts `[data-testid="simple-chat-overlay"]` and `[data-testid="execution-message"]` for that process.

## Failure modes

- If `InteractiveTerminal` falls back to `contextProcess` when `propProcess` is `undefined`, any active plain shell panel adopts the newly loaded headless `AgenticProcess` during `load-process.ts`'s pre-commit context write and mounts a duplicate `SimpleChatPane` (`[data-testid="simple-chat-overlay"]`) inside the plain shell's pooled `TerminalPanel`.
- Because a newly opened plain shell tab is later in `TerminalPool` DOM order than the original agent tab, Playwright locators using `.last()` on `[data-testid="execution-message"][data-role="assistant"]:visible` resolve the duplicate message inside the plain shell panel right before React Router hides that panel (`visibility: hidden`), causing clicks to spin on `"element is not visible"` until timeout (seen in `ui/tests/manual_regression/links/command_links_all_modes.md.ts` Vibe and UI chat command-link tests).
