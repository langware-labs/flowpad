---
id: e327dd9b-dfa1-45fb-a2a6-01aab8f739f4
title: Hub-Only Issues Query Gate
tags:
- breadcrumb.test.hub_issues_gate.rules
description: Gate useIssues /graph/issue query on cloud auth and non-Local privacy
  mode so fresh signed-out desktop home loads never hit HTTP 409.
---
# Hub-Only Issues Query Gate

> Ground truth. Proven by RCA on 2026-12-21. Do not edit without the user's approval.

```breadcrumb
tag: breadcrumb.test.hub_issues_gate.rules
sites:
  - rel_path: "ui/tests/unit/use-issues-gate.test.tsx"
    line: 21
    note: "FAILING? useIssues queries hub-only /graph/issue — gate on cloud auth & non-Local privacy mode; read rules before editing"
```

## Expected behavior

Loading `/dock/home` on a fresh or signed-out Desktop instance — or when Privacy Mode is `local` — must render without console errors or failed network requests. `useIssues()` must return `{ issues: [], isLoading: false }` without issuing `GET /api/v1/graph/issue` until the client can reach the hub (cloud-authenticated and not in Local privacy mode). When cloud-authenticated in Connected mode on Desktop, or signed in on the Hub runtime, `useIssues()` queries `/graph/issue` as normal.

## Internals

- Backend `Issue` (`flow_sdk/builtin/issue.py:20`) declares `_hub_only: ClassVar[bool] = True`.
- Backend hub-reflection routing (`flow_sdk/server/routes/_hub_reflect.py:250,273-274,369-371`) evaluates `_online()` (`is_logged_in() and not is_local_mode()`) in `decide()`. For any `_hub_only` entity when `_online()` is `False`, it returns `Route.UNAVAILABLE`, which `graph.py` turns into HTTP `409 Conflict` (`"Not signed in to the hub."` or `"Local mode is enabled — hub calls are disabled."`).
- On `/dock/home`, `VibeNewChat` (`ui/src/pages/flow-page/vibe-new-chat.tsx:36`) calls `useHomeTiles()` (`ui/src/components/home-tiles/HomeTiles.tsx:95`), which calls `useIssues()` (`ui/src/components/asset-counters/issue-counters.tsx:147`). `useHubHomeTiles()` (`HomeTiles.tsx:150`) also calls `useIssues()`.
- `useIssues()` (`ui/src/components/asset-counters/issue-counters.tsx`) must mirror backend `_online()` using `useCloudAuthed()` (`ui/src/hooks/use-cloud-authed.ts`) and `usePrivacyMode()` (`ui/src/hooks/use-privacy-mode.ts`), passing `{ enabled: authed && !isLocal }` to `useEntitiesQuery<Issue>(ALL_ISSUES, { enabled })`.
- `useEntitiesQuery` (`ts_sdk/src/react/hooks/entity-hooks/useEntitiesQuery.ts:155-169`) skips `dataManager.watchQuery` completely when `enabled === false`, producing zero HTTP traffic and `{ data: undefined, isLoading: false }`.

## Invariants

- Every frontend hook that queries a `_hub_only` entity (`Issue`, etc.) unconditionally on a shared/desktop view must gate its query on `useCloudAuthed() && !isLocal` (mirroring backend `_online()`), not rely on catching 409 responses (browsers log every HTTP 409 to the console as `Failed to load resource: the server responded with a status of 409 (Conflict)`).
- Backend `_hub_reflect.py` keeps returning HTTP `409 Conflict` for `_hub_only` entities when offline/local; the contract is enforced on the client by not firing the request when offline.
- When `enabled` is `false`, `useIssues()` returns a stable empty array reference and `isLoading: false` so consumers (`useHomeTiles`, `useHubHomeTiles`, `IssueCountButton`) stay clean and avoid spurious re-renders.

## Failure modes

- Calling `useEntitiesQuery<Issue>(ALL_ISSUES)` without `{ enabled }` fires `GET /api/v1/graph/issue` immediately on every `/dock/home` mount.
- On a signed-out Desktop backend (or in Local privacy mode), the backend answers `409 Conflict`, Chromium logs `Failed to load resource: the server responded with a status of 409 (Conflict)`, and `ui/tests/manual_regression/general/current_activity_recent_sessions.md.ts` (`home renders without console errors on fresh load`) fails.
