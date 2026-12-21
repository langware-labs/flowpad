---
id: e79f02f5-9fca-4d61-9a54-91f1934b66bc
title: Conversation and stream_inbox route preloading
tags:
- breadcrumb.test.conversation_preload.rules
description: Preload ConversationRoute and StreamInboxView in preloadDockModules so
  cold route boots overlap with initSdk instead of stalling after setupTabAndAdopt
---
# Conversation and stream_inbox route preloading

> Ground truth. Proven by RCA on 2026-12-21. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.conversation_preload.rules
sites:
  - rel_path: "ui/tests/unit/conversation-preload.test.ts"
    line: 32
    note: "FAILING? read this tag's rules before editing"
```

## Expected behavior

Navigating cold to `/dock/conversation/<id>` or `/dock/stream_inbox` must start fetching the route's lazy view chunk (`@src/components/conversation` or `@src/components/stream-inbox-view/StreamInboxView`) during `loadAgentApp` before `initSdk` completes, overlapping chunk fetch with cold SDK bootstrap instead of waiting until React mounts `ContentPanel`.

## Internals

- `ui/src/routes/loaders/main-loader.ts` (`loadAgentAppBody`, line 157) calls `preloadDockModules(requestUrl)` immediately before `await initSdk(params)`.
- `ui/src/pages/flow-page/content-panel/content-panel.tsx` (lines 130–135) lazy-loads `ConversationRoute` from `@src/components/conversation` and `StreamInboxView` from `@src/components/stream-inbox-view/StreamInboxView`.
- `ui/src/routes/loaders/preload-dock-modules.ts` (`preloadDockModules`) maps `topView === 'conversation'` to `import('@src/components/conversation')` and `topView === 'stream_inbox'` to `import('@src/components/stream-inbox-view/StreamInboxView')`.
- Under Vite dev (`avoid-304-shm-spike` in `ui/vite.config.ts:120`), `@src/components/conversation` pulls ~178 unbundled ESM modules; overlapping that fetch with `initSdk` saves ~1.3–1.7s per cold conversation boot.

## Invariants

- Every lazy top-level dock view rendered by `ContentPanel` that is entered cold (`/dock/conversation/...`, `/dock/stream_inbox`, `/dock/tag/...`, `/dock/web-app/...`, etc.) has a matching branch in `preloadDockModules`.
- Each branch preloads only its own route's chunk and never imports unrelated views.
- Browser tests exercising `/dock/conversation/<id>` (such as `ui/tests/manual_regression/automations/message_tags.md.ts`) should rely on live WebSocket updates (`FlowMessage.set_tags` → `change_tags` → `notify_updated()`) rather than repeating full cold SPA reloads inside tight loops.

## Failure modes

- Missing `conversation` or `stream_inbox` branches in `preloadDockModules` serialize ~178 dev module requests after `setupTabAndAdopt`, adding 1.3–1.7s to every cold conversation boot.
- Combining that serial stall with multiple redundant `page.goto()` / `page.reload()` cycles under Vite dev (each fetching ~1,757 HTTP 200 requests) exhausts Playwright's 60s test timeout in `message_tags.md.ts`.
