---
id: ae5d0003-b78e-442f-bbee-1f9159e73f71
title: Agent schedules dialog closes on navigation
tags:
- breadcrumb.test.schedules_dialog_navigation.rules
description: Clicking Runs or Open trigger inside the schedules modal closes the dialog
  immediately instead of waiting for NavigatorSlot unmount
---
# Agent schedules dialog closes on navigation

> Ground truth. Proven by RCA on 2026-12-20. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.schedules_dialog_navigation.rules
sites:
  - rel_path: "ui/tests/unit/agent-schedules-dialog-navigation.test.tsx"
    line: 119
    note: "FAILING? Read breadcrumb.test.schedules_dialog_navigation.rules before editing AgentSchedulesSection or AgentScheduleSection"
```

## Expected behavior

Clicking any navigation link inside the agent schedules modal (`agent-schedules-dialog`) — **Runs** (`agent-schedule-runs-*`), **Open trigger** (`agent-schedule-trigger-*`), or the schedule name button (`agent-schedule-open-*`) — closes the modal immediately in the same click handler as `navigation.openDock(...)`. Returning to the agent editor (including via an immediate `history.back()` / `page.goBack()`) never leaves `agent-schedules-dialog` or its Radix `DialogOverlay` (`z-50 bg-black/80`) open over the page.

## Internals

- `ui/src/components/agent-resources/AgentSchedulesSection.tsx` (`AgentSchedulesSection`): owns local modal state `const [adding, setAdding] = useState(false)` and renders `<Dialog open onOpenChange={setAdding}>` (`data-testid="agent-schedules-dialog"`) wrapping the lazily loaded `AgentScheduleSection`. Passes `onNavigate={() => setAdding(false)}` into `AgentScheduleSection`.
- `ui/src/components/assets/editor/agent-profile/AgentScheduleSection.tsx` (`AgentScheduleSection`, `openRuns`, `openTrigger`): accepts optional `onNavigate?: () => void`. Both `openRuns` (`DockPointer.forProcessRuns({ trigger_id })`) and `openTrigger` (`DockPointer.forAutomations({ trigger })`) invoke `onNavigate?.()` alongside `navigation.openDock(...)`.
- `ui/src/navigation/NavigatorSlot.tsx` (`NavigatorSlot`): mounts `AssetsNavigatorSwitch` (which hosts `AgentSchedulesSection`) for `ViewType.ASSETS` / `ViewType.PROJECT` and unmounts it for `ViewType.PROCESS_RUNS` only after React commits the lazy target view's `startTransition` render — NOT synchronously when `history.pushState` updates the URL.

## Invariants

1. **Modal navigation never relies on parent unmount to dismiss.** `AgentSchedulesSection` must explicitly set `adding` to `false` via `onNavigate` whenever a navigation action inside `AgentScheduleSection` fires.
2. **Local modal dismissal only.** `onNavigate` only clears local dialog state (`setAdding(false)`); it never writes `dataContext`, viewer stores, or global active state before `navigation.openDock(...)` (URL-first navigation rule).

## Failure modes

- Omitting `onNavigate={() => setAdding(false)}` from `AgentSchedulesSection` / `AgentScheduleSection` leaves `adding === true` after `navigation.openDock(...)` pushes `/dock/process-runs?trigger_id=...` into browser history. If the target run is already `done` and `page.goBack()` executes before React finishes the lazy `<RunsView />` transition and unmounts `NavigatorSlot`, the browser returns to the agent editor with `agent-schedules-dialog` still open and its Radix `DialogOverlay` (`bg-black/80`, `z-50`) intercepting all pointer events (blocking `navigator-section-schedules` in `ui/tests/manual_regression/triggers/scheduled_agent_run.md.ts:156`).
