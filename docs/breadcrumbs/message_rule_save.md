---
id: 3994f29e-1a63-46bc-b52f-f62528fe402e
title: Message rule Save→Try transition lock
tags:
- breadcrumb.test.message_rule_save.rules
description: Lock Try and Save on an isNew MessageRulePage from save start until the
  saved rule route mounts so clicking Try while that route is still loading never
  creates a duplicate trigger
---
# Message rule Save→Try transition lock

> Ground truth. Proven by RCA on 2026-12-21. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.message_rule_save.rules
sites:
  - rel_path: "ui/tests/unit/automations/message-rule-save-transition.test.tsx"
    line: 75
    note: "FAILING? read this tag's rules before editing"
```

## Expected behavior

When a user saves a brand-new message rule (`?creating=message`), the form creates the rule once and navigates to `/dock/automations?trigger=<id>`. Until the saved rule's `MessageRulePage` (`data-automation-id="<id>"`) has mounted, both **Save** (`automation-save`) and **Try it on recent messages** (`message-rule-try-run`) on the outgoing unsaved form stay disabled and cannot trigger a second `Trigger.createAutomation` call. If the initial create request fails, both buttons re-enable so the user can retry. Once the saved rule's page mounts, **Try** is enabled and calls `Trigger.decideOnRecent(triggerId, { limit: 20 })`.

## Internals

- `ui/src/components/automations/AutomationsView.tsx:25` keys `<AutomationPage key={route.trigger ?? \`new-${route.creating}\`} route={route} />`, so navigating from `creating=message` to `trigger=<id>` unmounts the `isNew` `MessageRulePage` and mounts a fresh instance for `<id>`.
- `ui/src/components/automations/MessageRulePage.tsx:187-216` (`doSave`) calls `save.mutateAsync({ triggerId, fields })` (backed by `useSaveAutomation` in `ui/src/hooks/automations/useAutomations.ts:226-242`) and then `navigation.openDock(DockPointer.forAutomations({ trigger: saved.id }))`.
- React Router v7 calls `history.pushState` synchronously (updating `window.location` to `?trigger=<id>`) and renders the new route in a later React commit. The app renders its router with `unstable_useTransitions={false}` (`ui/src/main.tsx`), so that commit is no longer a `React.startTransition` that urgent updates can overtake for hundreds of milliseconds, as it was when this was proven; the gap is short, not gone. Until it commits, the `isNew` `MessageRulePage` (`triggerId === null`, `data-automation-id="new"`) stays mounted after the URL has already changed.
- `ui/src/components/automations/MessageRulePage.tsx:237-241` (`doTry`) runs `if (triggerId && !dirty) return void tries.refetch(); await doSave();`.

## Invariants

1. On an `isNew` `MessageRulePage`, `saveLocked = save.isPending || (isNew && save.isSuccess)` MUST disable both `automation-save` and `message-rule-try-run` continuously from the moment create starts until the `isNew` component unmounts.
2. `doSave()` and `doTry()` MUST refuse to start a second create on an `isNew` instance once create is in flight or has already succeeded (guarded synchronously with a ref; unlocked in `catch` if create fails before succeeding).
3. On an existing saved rule (`!isNew`, `triggerId !== null`), `saveLocked` reduces to `save.isPending`, so editing, re-saving, and running Try remain unaffected.

## Failure modes

- Leaving `message-rule-try-run` enabled while `save.isPending` or `isNew && save.isSuccess` lets a click (human or Playwright right after `toHaveURL(/\/dock\/automations\?trigger=/)`) hit the still-mounted `isNew` page before the saved rule's route has committed.
- `doTry()` sees `triggerId === null`, skips `tries.refetch()` (`0x GET /api/v1/graph/trigger/<id>/decide_on_recent`), and calls `doSave()` a second time (`2x POST /api/v1/graph/trigger/create`), producing a duplicate rule and leaving the Try list empty (`expect(rows.first()).toBeVisible()` times out in `ui/tests/manual_regression/automations/stream_inbox_automations.md.ts:215`).
