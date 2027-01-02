---
id: 15fbff2d-38e8-4478-8e86-c75e2fb46020
---
# Dock loading — one algorithm, seven steps

Every click that changes what is shown ends at a URL (`/dock/...` or `/win/...`),
and every URL is loaded the same way. This page is the contract; the code points
back here, and each invariant has a test that fails when it breaks.

```
URL ─▶ 1 PARSE      DockPointer.fromUrl                            pure
     ─▶ 2 CANON     canonicalizeDockUrl(path, search) → url | null  pure, composed
     ─▶ 3 RESOLVE   per-view identity redirects                     read-only, cache-first
     ─▶ 4 COMMIT    setupTabAndAdopt: materialize the tab, write context
     ─▶ 5 LAYOUT    resolveDockLayout(dock, isVibe, hasVibeSession) pure, the only layout rule
     ─▶ 6 RENDER    layout frame + view body; terminals render in the TerminalPool
     ─▶ 7 ATTACH    view mount effects (process/shell open, pty-stream) — first mount of a tab only
```

| Step | Where | What it may do |
|---|---|---|
| 1 Parse | `ui/src/navigation/DockPointer.ts` | Nothing but parse. |
| 2 Canonicalize | `ui/src/routes/loaders/canonicalize.ts` | Rewrite retired spellings (legacy `/display/<proc>`, the workspace display host outside Vibe, retired WorldView and credential views). The rewrites are composed, so a URL needing several still redirects once. Also in the dispatcher: the `supported_pages` redirect, a dead project scope, bare `/dock`, legacy asset-fs paths. |
| 3 Resolve | `resolveShellRoute` in `load-shell.ts` (shell URLs); `scopeAssetFileToItsProject` in `main-loader.ts` (Assets file URLs); `nanoAppPage` in `load-asset.ts` (a one-file app named by its id); per-view loaders in `load-dock-pointer.ts` | Identity-based redirects, before anything is written: a process that is certainly gone falls back to a sibling, a process URL is aligned to its project's scope, a shell a process owns goes to the process's scoped URL in one hop, an unscoped Assets file URL takes the scope of the project whose mount holds the file (by path, so an unindexed file resolves too). The registered load redirects (`ui/src/routes/loaders/load-redirects.ts`) run here too, first redirect wins, in the order `home-loader.ts` imports them (each module registers itself): the journey, agent auto-launch, the project home page on a `?homePage=open` load (`docs/navigation/project-home-page.md`); `home-loader.ts` registers the restore of the last place last. |
| 4 Commit | `setupTabAndAdopt` (`ui/src/tabs/tab-content-lifecycle.ts`) + the per-view loader | Materialize the tab from the tab snapshot and write context (project, process, shell, workdir). |
| 5 Layout | `ui/src/navigation/dock-layout.ts` | Pick the frame: asset workspace, Vibe workspace, Vibe new-chat / no-process home, or the content panel. A HOST tab (`VIEWER_REGISTRY.hostsTabs`, e.g. `/dock/vibe/…`) renders its workspace whatever the ambient mode. `flow-page` renders the answer. |
| 6 Render | `flow-page` → layout → `ContentPanel` body | Render. A terminal body (`TabbedTerminal`) is a *slot*: it shows a panel the pool owns. |
| 7 Attach | `TerminalPanel` (`ui/src/components/terminal/TerminalPanel.tsx`), chat panes | The runtime side effects: `process.start()` / `shell.start()` (`/open` + attach), the pty-stream replay, `loadHistory()` for chat views. Once per mount of the panel, not per activation — and a panel mounts once per tab, except an ended agent's (I6). A terminal's first mount fetches `pty-stream?since=checkpoint`: a stored replay checkpoint plus only the frames after it (below). |

## Cold open: checkpoint + tail

A terminal's first mount rebuilds its screen from the recorded PTY stream
(`flow_sdk/compute/providers/desktop/pty_stream_file.py`). Replaying a long
session's every frame in a headless xterm took most of a 2 s open, so a client
that has replayed posts the result back — `POST /api/v1/shell/{id}/pty-stream/checkpoint`
`{frame, cols, rows, last_seq, serialized}` — and the next cold open fetches
`GET …/pty-stream?since=checkpoint`: the checkpoint and only the frames after it.
Nothing after it → the checkpoint IS the screen, no replay at all.

- Frames are numbered **absolutely**: the stream header's `base` counts what the
  rolling cap dropped from the front, so a checkpoint survives truncation. One
  older than the retained window, or newer than the file, is not used — the full
  stream is served. The checkpoint is deleted with the recording.
- A checkpoint is only stored for a replay of ≥ `CHECKPOINT_MIN_FRAMES` frames
  (`pty-replay.ts`); below that the tail replays in milliseconds.
- The first open ever of a recording still replays it whole — only a client
  (a terminal emulator) can make the checkpoint. Every later cold open (reload,
  another window, another day) starts from it.
- Equivalence: `ui/tests/unit/pty-replay-checkpoint.test.ts` (checkpoint + tail ==
  full replay at every split point, across resizes and a split multi-byte glyph);
  `tests/unit/test_pty_stream_checkpoint.py` (numbering, truncation, staleness).

## Invariants

- **I1 — one entry.** Every `/dock` and `/win` URL goes through steps 1–4 in
  `loadAgentApp` (`ui/src/routes/loaders/main-loader.ts`). A loader failure renders
  through the dock-load-error store; it never throws out of the router.
- **I2 — at most one redirect, decided before any write.** Syntactic rewrites are
  composed in step 2; identity redirects happen in step 3, before a tab is
  minted. Re-running the loader on a redirect target yields no further redirect.
- **I3 — loaders do no runtime work.** Steps 1–4 may fetch an entity or project by
  id on a cache miss, and nothing else: no PTY attach, no realtime wait, no
  `loadHistory`, no list the view fetches for itself, no re-listing tabs the
  snapshot already holds.
- **I4 — a warm visit asks the backend for nothing.** Loading a place already
  visited makes no request the navigation waits on. Fire-and-forget recency
  stamps (`…/activate`) are the only requests allowed.
- **I5 — one layout rule.** `resolveDockLayout` is the only place that decides the
  frame; nothing else branches on URL shape to pick a layout.
- **I6 — a runtime lives as long as its tab.** `TerminalPool`, mounted once in
  `RootLayout`, renders every terminal panel ever shown through a portal into a
  container it owns. All containers share one stack, full size, that sits in the
  slot shown last — a `TerminalSlot`, which `TabbedTerminal` places for the tab
  the URL names; a tab switch only flips which panel is visible
  and moves nothing, so no panel is re-laid-out and every scroll offset stays. A
  change of layout moves the stack whole, once (to the new slot, or to a
  full-size parking when no slot is on screen), and the pool puts scroll offsets
  back — it never unmounts a live terminal, so nothing re-opens, re-streams or
  replays. A workspace's session pane (`WorkspaceSessionPane`) is an ADOPT slot:
  it takes its own session's container and never the stack — the pane is about a
  third of the page, and the stack following it would lay every other pooled
  terminal and chat out at that width. The adopted panel is active on the
  workspace's own address and on every child's (`workspacePanelKey`), and bare
  (no toolbar, bottom bar or side drawer). A panel goes when its tab closes. (Moving single panels into a 0×0
  parking re-laid-out a long chat at zero width on every switch away: 7–15 s on
  prod 0.2.179, FLOWPAD-2193.)

  **One narrowing — an ended agent.** A process that has ended (`stopped` /
  `failed`, `isProcessEnded`) or whose worker rests (`resting`) has no PTY left to follow, so its pooled terminal
  is given back while its tab is **not the one shown**: when the process ends
  behind another tab, or when the user leaves a tab whose process had already
  ended. The panel unmounts through the same path a closed tab takes (the xterm
  is retired, the sync session disposed, the pool's scroll offsets for it
  forgotten); the tab, its URL and its chip are untouched. Visiting the tab again
  is a cold mount, the same as a reopened tab: the panel starts the agent again
  and replays its recording (step 7). The pool never gives back the panel a slot
  shows or the URL names, a running or not-yet-started process, a plain shell,
  or a headless chat (it holds no terminal, and remounting a long chat is the
  redraw this invariant exists to prevent). There is no cap and no eviction by
  age: every running agent and every shell keeps its mounted terminal.

  **The page in a frame** (`PersistentIframe`) lives as long as its tab too. The
  frame of an app, an HTML document or a web page stays while a tab that showed it
  is open, so a visit back finds it as it was, and is freed with the last of them;
  one still on screen goes when its view leaves.
- **I7 — a redirect takes the place of the URL being loaded, and only that URL.**
  Loaders just `redirect()`; the router's `dataStrategy`
  (`redirectHistoryStrategy`, `ui/src/routes/loaders/redirect-history.ts`) decides,
  once per load, whether every redirect replaces. React Router writes history only
  after the loaders finish and fixes a redirect's push/replace from the redirect
  alone, never from the navigation that caused it, so no choice made inside a
  loader is right in both cases:

  | URL reached by | in history yet? | `replace()` | `redirect()` |
  |---|---|---|---|
  | a click (`openDock`, a push) | no | erases the page the click came from | right |
  | `replaceDock` (a replace) | no | right | right (the navigation's replace is kept) |
  | cold load, reload, Back/Forward | yes | right | leaves the URL as a Back step that bounces forward |

  The strategy replaces when the address bar already shows the URL being loaded
  (path + search) and otherwise strips the replace flag. Importing `replace` from
  `react-router` in `ui/src` is a lint error. (Loaders used to hand-pick
  `replace()`: following a link in a markdown doc to an unscoped file erased the
  doc from Back, 2026-10-24.)

## Where each invariant is tested

| Invariant | Test |
|---|---|
| I1, I2, I4 | `ui/tests/unit/dock-loader/dock-loader-matrix.test.ts` — the real `loadAgentApp` over every URL family in `tests/fixtures/dock_address_contract.json` plus a row for every `ViewType` the fixture lacks (a coverage guard fails on a new view type without a row), with every `apiClient` request recorded by `ui/tests/utils/dock-loader-harness.ts` |
| I2 (step 2) | `ui/tests/unit/dock-loader/canonicalize.test.ts` |
| I5 | `ui/tests/unit/dock-loader/dock-layout.test.ts` |
| I7 | `ui/tests/unit/dock-loader/loader-redirect.test.ts` — a real `createBrowserRouter` with `redirectHistoryStrategy` on jsdom history, for a loader using `redirect()` and one using `replace()`: a click that redirects is one new entry and Back returns to where it was clicked, a replacing navigation stays a replace, a cold load that redirects leaves no extra entry |
| I6 | `ui/tests/unit/terminal-survives-layout-swap.test.tsx`, `ui/tests/unit/terminal_tab_switch_keeps_xterm_mounted.test.tsx`, `ui/tests/unit/terminal-pool-switch-moves-nothing.test.tsx` (a switch moves no pool node; a layout change moves the stack whole; parking is full size), `ui/tests/unit/terminal-pool-releases-ended-agent.test.tsx` (an ended agent's panel goes once its tab is not shown and comes back cold; a running agent, a plain shell and a headless chat stay), `ui/tests/unit/terminal-pool-forgets-dropped-panel-scroll.test.ts` (a panel that leaves the pool takes its scroll offsets with it), `ui/tests/unit/session-layouts-random.test.tsx` (a seeded walk over a session's tab, its workspace on its own address, on a document tab and beside a terminal tab: one runtime per session, exactly the panels on screen active, a shown panel sits in its pane, the stack never enters a workspace pane, no transport switch from a layout change), `ui/tests/unit/terminal-pool-adopt.test.ts` (a workspace pane takes its own panel and never the stack), `ui/tests/unit/html-preview-served-url.test.tsx` (a document's frame stays while a tab that showed it is open and goes with the last one) |
| All, in a browser | `ui/tests/manual_regression/navigation/` — `every_place_renders` (real entities, every mode), `terminal_round_trips` (a live terminal → every kind of place → back) and `chat_round_trips` (a long chat keeps its node and scroll position across a tab switch and a layout change) |
| Speed | `ui/tests/manual_regression/navigation/tab_switch_perf.md.ts` — budgets on a production build (below), including leaving and returning to a long chat |

## Traps that broke this before

- **A second dispatch in render.** `flow-page` used to pick its layout from its
  own predicates, and each layout mounted its own `ContentPanel`. The terminal
  keep-alive lived inside one of them, so shell → asset → shell rebuilt the
  terminal (2026-09-27). The fix is structural: layout is a pure rule, runtimes
  live above every layout.
- **A global read at render time.** `dataContext` is a singleton that does not
  re-render anything. A body that filters by `dataContext.project` lags the URL
  by a render when the project moves; read the subscribed `useContext()` project.
- **"Warm" measured per component.** A panel counted warm only while its own
  component instance lived. The pool's `has(key)` is the only warm/cold truth.
- **Every pooled panel reads the view mode.** The mode (Standard ⇄ Advanced) is one
  app-wide value, and a pooled panel is alive whether or not it is shown. A flip used
  to mount a full chat pane in EACH pooled chat and unmount them all on the way back
  (11 s with three long chats pooled), and the tab being LEFT — still "active" for
  the one commit before the pool's `shown` caught up with the URL — remounted its own
  against the new mode. Now `isActive` is `shown` AND the URL's tab in the same
  render, and a chat pane mounts the first time its panel is shown as chat and is
  hidden, never rebuilt, when the mode moves on (`terminal-headless-roundtrip.test.tsx`,
  and the mode-flip budget in `tab_switch_perf.md.ts`; 2026-09-30, FLOWPAD-2193).
- **A preference hook that re-renders on every preference.** `usePreference(tag)`
  binds to the store's version counter, not to its key, so every reader re-renders
  on ANY preference change — and a Standard ⇄ Advanced flip saves the view mode.
  `MarkdownView` read the locale through it, so each flip re-rendered and re-parsed
  every message of a long chat: 600 of them, 2.5-4.5 s per flip, first or fifth
  (2026-09-30, FLOWPAD-2193). A component rendered many times over that only READS
  a value uses `usePreferenceValue` (primitives only), which re-renders on its own
  key alone (`ui/tests/unit/markdown-view-ignores-unrelated-preferences.test.tsx`).
- **A loader that re-runs on a search change.** The root loader is init-once
  (`initSdk` + `applySupportedLocales`), but React-Router re-runs any loader when
  the search string changes, and the first tab switch after a page load changes it
  (`?viewMode=…&scope-…` → `?scope-…&viewMode=…`). The re-run re-activated the
  same locale; Lingui announced a change and every i18n consumer re-rendered past
  its `memo` — 2.7 s for a 900-row chat, on that first switch only (2026-09-30,
  FLOWPAD-2193). The root route now answers `shouldRevalidate: () => false`
  (`ui/tests/unit/root-loader-revalidation.test.ts`).

## Why did it navigate

Every navigation has one **cause** (`NavigationCause`: id, who, how, what, why). A click handler passes nothing:
the last real click or key press is the cause. Code that navigates with nobody clicking passes its own
(`openDock(dock, undefined, { cause: { actor: 'system', trigger: 'sync' } })`); without one it is logged as
`unknown` with its caller. The cause travels beside the `DockPointer`, never in it, is sent when the tab is
opened, and is stored on the tab. A loader takes `currentNavigation()` once at its start, so a slow one never
writes under a newer click's id, and a redirect keeps the id. Lines and how to read them: the `navigation` tag
in `.claude/skills/toplog/tags.md`.

## Speed budgets

Measured from the app's own `tab_switch` trail (`start` → `ready` for a terminal,
`painted` for a page) on a production build (`vite build` + `vite preview`), p90,
asserted by `tab_switch_perf.md.ts` — never raised; a miss is a slow path to fix.

The spec also prints every request that fell inside a switch's `start` → `loader`
window, but asserts on none of them: from the browser a request can be placed in
time and not attributed to an issuer, and that window holds ~195 concurrent widget
reads per run. A background entity read that merely overlapped the first warm
switch once failed it as "a warm switch waited on the backend" (2026-09-28). I4 is
asserted in the unit matrix, where the loader is the only thing running.

| Switch | Budget | Measured 2026-09-27 |
|---|---|---|
| Warm tab switch (terminal / document / plain shell) | ≤ 150 ms (CI: 400) | 85 / 53 / 67 ms |
| Project switch between visited projects | ≤ 300 ms (CI: 550) | 86 ms |
| Cold open of a large recording (3.9 MB screen), from its checkpoint | ≤ 1 s (CI: 1700) | 440–528 ms |
| First open ever of that recording (makes the checkpoint) | reported | 957–1149 ms |

## Running the browser tier

The terminal specs need a worker without an LLM: `tests/fixtures/mock_worker_bin/claude`
is a scripted `claude` (banner marker, echo, `flood N`). Put it first on a
disposable instance's PATH, with `tests/fixtures/mock_worker_shell` as `$SHELL`
(it answers capability discovery's login-shell PATH probe with that PATH):

```bash
PATH=$PWD/tests/fixtures/mock_worker_bin:$PATH SHELL=$PWD/tests/fixtures/mock_worker_shell \
  scripts/instance_ctl.sh launch dlm-7
cd ui && node --max-old-space-size=8192 ./node_modules/vite/bin/vite.js build --mode dlm-7 \
  --outDir /tmp/dist-dlm7 --assetsDir _bundle      # _bundle: clear of the /assets API proxy
node ./node_modules/vite/bin/vite.js preview --mode dlm-7 --outDir /tmp/dist-dlm7 --port 5007 --strictPort &
VITE_PORT=5007 FLOW_INSTANCE=dlm-7 FLOWPAD_PERF_GATE=1 npx playwright test \
  --config tests/manual_regression/navigation/playwright.config.ts
```

Run it against a production preview, not the Vite dev server: dev servers of
several instances share `ui/node_modules/.vite` and clobber each other's
optimized chunks. CI does the same in `.github/actions/e2e-tests`.
