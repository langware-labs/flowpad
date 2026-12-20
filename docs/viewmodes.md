---
id: d344b080-a33a-4cf3-8916-cec2b50d3199
title: View Modes
---

# View Modes — Vibe / Standard / Advanced / Dev "skin" system

> **2026-10-11 — a mode belongs to a session tab.** The footer selector is gone and
> there is no app-wide mode. Only a session dock (`/dock/shell/agentic_process-…`,
> `/dock/vibe/…`) and a child its workspace hosts carry `?viewMode`; every other page
> drops it (`DockPointer.carriesViewMode`) and has one look. The home is always the
> tabless Vibe hero. A session's tab remembers the mode it was last shown in
> (`AgenticProcess.last_mode`, `VIEW_MODE_STORE.tab = TabOpen`); a session with no
> memory opens in the last mode the user selected with a session's own switch
> (`lastSelectedViewMode()`). Sections below that describe the footer control or
> `Project.last_mode` are history.
>
> Both halves of that memory — the mode, and the address the session's one tab row
> reopens (`/dock/vibe/…` or `/dock/shell/…`) — are saved in the background, one save
> at a time, and read the presentation shown LAST at once: an answer or a tab list
> still on its way never puts an older one back (`stamp` in `view-mode-memory.ts`;
> `TabManager.repoint` and `Tab.holdPointer`). The hold ends with the save's answer,
> so another window's change is read as usual.

> **2026-12-05 — Vibe is a layout; it states no transport.** A session's switch has
> two parts: **Terminal | Chat** is what the session RUNS AS (the pair
> `SessionRunsAsSwitch`, shown Vibe open or closed), **Vibe** turns the
> workspace layout on and off (in the session bar). A workspace shows its session on whichever transport
> it is on — the terminal is its left pane while the session runs on a PTY — and
> entering, leaving, reloading or moving between its tabs never starts or ends a
> worker. See "The ONE sanctioned exception" below.


A single global flag, **View mode**, lets a user dial the whole UI across four
tiers: **Vibe** (creator workspace, the default) ⊂ **Standard** (calm, minimal) ⊂
**Advanced** (power-user) ⊂ **Dev** (full developer internals). It is picked from
the footer selector and behaves like the theme: one switch, app-wide.

The footer control labels each mode by the **surface it shows**, not by its rank —
Vibe, **Chat** (`standard`), **Terminal** (`advanced`), Dev — because the selector
is what picks the workspace / chat pane / xterm, and rank names would tell the user
about an internal hierarchy instead of what they get. The enum values stay
`standard`/`advanced` (persisted preference, URL param). The first three always
render; Dev stays hidden until a double-click on the selected Terminal button
reveals it (revealing never selects), and that reveal is deliberately not
persisted. `window.setDev(true)` still works.

Vibe has its own doc — [Vibe Mode](modes/vibe_mode.md) — because it adds a layout
(chat + Display) rather than only hiding chrome. Everything below applies to all
four tiers.

This doc is the methodology + developer guidelines for building UI that honors
View mode. **Read the skin-layer rule before adding a single conditional.**

## The skin-layer rule (non-negotiable)

> A view mode may change **where** something renders and **whether** it is shown.
> It may **never** change data, hooks, handlers, SDK/entity behavior, or the
> button/dialog primitives themselves.

Standard and Advanced are the **same app** with a different skin. SDK, hooks,
data fetching, backend calls, and the base components are identical in both
modes — the only difference is **layout and visibility**.

Concretely this means:

- **No conditional hooks.** Never `if (isAdvanced) useX()`. All hooks run
  unconditionally, in the same order, in both modes. (React requires this, and
  it's also what keeps toggling instant and state-preserving.)
- **No mode-gated data.** Don't skip a fetch, subscription, or computation
  because the result is hidden in one mode. Build the data once; hide the view.
- **No forked business logic.** A handler does the same thing in both modes. If
  Standard "can't" do something, it's because the *control* isn't shown, not
  because the *logic* changed.
- **Primitives are mode-agnostic.** `ShareButton`, `FavoriteStar`,
  `ExportEntityButton`, etc. know nothing about View mode. Layouts arrange them.

Why so strict: a mode toggle that resets state, refetches, or unmounts live
work is a bug surface. Keeping mode a pure presentation concern makes it cheap,
instant, and impossible to break the data layer with.

### The ONE sanctioned exception — session surface

An agent session's **transport** follows what its TAB states, and this is
deliberate. It is BIDIRECTIONAL (FLOWPAD-2105): a **Terminal** tab *requires* an
interactive PTY (`viewModePtyMode`), so selecting Terminal switches the live
worker to `WorkerMode.Interactive`; a **Chat** tab switches it back to
`WorkerMode.CLI`
(`ui/src/components/terminal/interactive-terminal/use-process-surface.ts`
reports what the screen states; the decision is the SDK's,
`ts_sdk/src/process/transport/`).

**Vibe states none.** It is a layout — and so is every workspace, a document tab
of one included, whatever `viewMode` its address carries. The reporter sends
`mode: null` for it ("whichever transport the session is on"), keyed on the
LAYOUT (`onScreenSession().workspace`), so opening, leaving, reloading or moving
between a workspace's tabs never starts or ends a worker. The workspace's left
pane is what the session runs as: its pooled terminal while it is on a PTY, the
chat otherwise (`workspacePane` in `ui/src/navigation/session-pane.ts`, placed by
`WorkspaceSessionPane` through an adopt slot of the terminal pool). The pane
follows the transport the session is CONFIRMED on: `switchMode` writes the asked
transport on the session before the server answers, so while a switch is in
flight the pane is the one being left (`transportSwitching`) — a terminal mounted
on a PTY the server then refuses would start one beside the chat worker.

Inside a workspace **Terminal | Chat is a request to the session**, not a
navigation (`askSessionTransport`, from `SessionRunsAsSwitch`):
the address does not change, the left pane does. It is answered by the same machine as a tab's request
— once, one switch at a time, waiting out a turn or background work — and it is
dropped when its switch fails, when a screen states a transport, or when the
session leaves the screen. The Vibe part of the switch never changes what the
session runs as: on opens the workspace around it, off goes to the tab of
whatever the session runs as. The one exception is a vibe-only agent's
session (`Agent.vibe_only`): it has no switch to come back with, so its workspace
still states the chat.
It draws no tab strip either, but it is a tab like any other: its Close closes it and
lands where the strip's X would (`landAfterClose`) — the next open tab, else home.
Both directions reach the backend through the **same** action, `switch-mode`:
`→Interactive` spawns the PTY and returns the same open payload the `open`
action does, so the client still does its live attach off the response, while
`→CLI` runs `_enter_cli_mode`, killing the PTY and persisting `visible=false` +
`pty_mode=false`. They used to differ — `→Interactive` went through `start()` /
`open`, which carries no mid-turn guard, and that let a mid-turn switch to
Terminal spawn a second worker onto the transcript a live headless turn was
still writing, losing that turn (FLOWPAD-2130). One route, one guard.
Both sides are one backend mutation driven by view mode — the mapping is
`surfaceForViewMode(mode) → 'vibe' | 'chat' | 'terminal'`
(`ui/src/contexts/view-mode-context.tsx`), the single reason View mode is *the*
mode selector rather than a skin. It replaced a second `chat mode` preference
that drifted out of sync with this one; one enum, one preference, one control.

Which pane one session tab draws — chat or terminal — is the pure `sessionPane(...)`
in `ui/src/navigation/session-pane.ts`, decided from the surface, the
session's transport and a waiting switch. `useSessionPane` is the hook a terminal
panel reads it through.

The chat can *render* either transport — it binds to the session's
transport-independent stream — but `pty_mode` is the session's **durable
transport intent**, and for a while nothing in `ui/src` ever wrote it back. That
made it a one-way latch: a session that had once visited the terminal stayed on
a PTY forever, across reloads included, with a chat drawn over it. Leaving the
terminal for a Chat tab hands the worker back, and Vibe is not that latch again:
it shows the terminal the session is on, with Chat one click away in the same
switch.

Why the round trip was once removed, and why it is safe now: the old kill fired
on a *healthy* worker at the wrong moment — the backend 409s a mid-turn switch,
and the refused kill was silently queued to land minutes later. That is a guard
problem, and the guard is now direction-split, because the two directions ask
different questions:

* `→Interactive` waits for **readiness** (`isReadyForInput`) — it has to spawn a
  worker and attach to it.
* `→CLI` waits on **busy** (`isBusy`), the same `is_turn_busy` predicate the
  backend 409s on, so the client and the server can never disagree. Using
  readiness here would strand the one session that most needs the switch: a PTY
  the user ended from the xterm (`/exit` → STOPPED) is neither busy nor ready.

Both directions leave the mode unrecorded on refusal, so the reconcile retries
the moment the worker goes idle rather than stranding the session on the wrong
transport. Each also forces `loadHistory({ force: true })` afterwards — the
**transcript** obligation is separate from the transport one and applies in
every direction, including chat→vibe where no transport changes at all, so a
turn produced on the surface being left is not missing from the incoming pane.

**The chat and the terminal are mutually exclusive, first sight included.**
Opening a Chat tab on a session that is still `pty_mode=true` (a reload, a
`?viewMode=standard` link) switches it to headless like any other mode change —
it used to be left on its PTY, so a question the agent then asked waited in a
terminal nobody could see. Opening a workspace on such a session shows that
terminal instead, so nothing waits unseen there either.

A switch the worker cannot take yet **waits, and says why**
(`SurfaceSwitchWaitNotice`): mid-turn (`busy`), or — after the turn ended —
background work the agent launched (`run_in_background`) still running in the
PTY, which `switch-mode` refuses with a 409 (`BACKGROUND_TASKS_RUNNING`) rather
than kill it. While a chat switch waits, `InteractiveTerminal` keeps the terminal
on screen under the notice instead of a chat over the live PTY. The session's
surface switch is greyed mid-turn (`busy`), as before; background work is not
`busy`, so that pick lands and the notice says why the switch is still waiting.

The other direction waits too: a chat worker the agent left background work in
(`background_work`) cannot take a switch to the terminal (the work belongs to its
process and would die with it). The notice then offers **Switch anyway**, behind a
confirmation that the switch ends the work — see `agent-management/mode-switching.md`.

Code still must not infer "this is the chat surface, therefore the worker is
headless" — during that wait it is not; read `pty_mode` /
`AgenticProcess.isHeadless` when that is what you mean.

## The toolkit — `@src/components/view-mode`

One import surface. State lives in `ui/src/contexts/view-mode-context.tsx`;
the barrel re-exports it alongside the components.

```ts
import {
  useIsAdvanced,   // () => boolean    — true if Advanced or Dev (hierarchy)
  useIsDev,        // () => boolean    — true only in Dev mode
  useIsVibe,       // () => boolean    — true only in Vibe mode
  useViewMode,     // () => ViewMode   — when you need the enum value
  ViewMode,        // enum { Vibe, Standard, Advanced, Dev }
  setViewMode,     // (ViewMode) => void
  getViewMode,     // () => ViewMode   — imperative read (also window.getView)
  AdvancedOnly,    // <AdvancedOnly reserve> — hide-in-Standard wrapper
  DevOnly,         // <DevOnly reserve> — hide-in-non-Dev wrapper
  ViewSwap,        // <ViewSwap advanced standard /> — layout swap
} from '@src/components/view-mode';
```

Also available as globals:
- `window.setView(mode)` — set to Vibe/Standard/Advanced/Dev
- `window.getView()` — read current mode
- `window.setDev(val?)` — set Dev mode (no arg = toggle between Dev and Advanced)
- `window.getDev()` — read Dev mode boolean

The mode is persisted as the prefMan preference `preferences.ui.view_mode` (a
**boot key**: seeded synchronously from `localStorage.viewMode` at startup and
mirrored back on every write, so first paint doesn't flash the default while
`preferences.json` loads). It is reflected as a
`data-view="standard|advanced|dev"` attribute on `<html>` (set on first paint and on
every change) so CSS can react app-wide.

The boot seed only exists once the app has run in that browser profile. A
consumer that paints a user-visible arrangement off the mode — rather than
skinning one already on screen — must therefore distinguish "nothing stored" from
"nothing read in yet", which `get()` alone cannot: use
`usePreferenceResolved(PrefKey.VIEW_MODE)` (or `useSessionSurface()`, which
returns `null` until it resolves) and hold the decision instead of rendering the
default and repainting. `AdvancedOnly` / `DevOnly` / `ViewSwap` need none of this
— they gate chrome around content that is already correct.

## Decision tree — how to gate a surface

| Situation | Use |
| --- | --- |
| Element identical in Advanced & Dev, hidden in Standard, in a **fixed grid/row** | `<AdvancedOnly>` (default `reserve`) |
| Identical in Advanced & Dev, hidden in Standard, in a **flow layout** | `<AdvancedOnly reserve={false}>` |
| Element visible **only in Dev**, in fixed layout | `<DevOnly>` (default `reserve`) |
| Visible only in Dev, in flow layout | `<DevOnly reserve={false}>` |
| The **arrangement differs** between modes (not just visibility) | slot-builder + two+ layout components + `<ViewSwap>` |
| Pure visual tweak (spacing, density, accent) | CSS `[data-view='advanced'] …` or `[data-view='dev']` selector |
| Imperative check in non-React code | `getViewMode()` or `getDev()` |

### `AdvancedOnly` — visibility with reserved space

`ui/src/components/view-mode/AdvancedOnly.tsx`. In Standard it keeps the element
mounted but `visibility:hidden` (default `reserve`), so its box still occupies
layout and **toggling causes no shift**. `reserve={false}` unmounts instead.

```tsx
// Top-row UsageBar — fixed-width column, reserve space so the search bar
// beside it never moves when toggling.
<AdvancedOnly className="w-72 shrink-0">
  <UsageBar />
</AdvancedOnly>
```

Because the element stays mounted, its hooks keep running (skin-layer rule —
data is unchanged). If a hidden subtree does meaningful recurring work, that's a
component-level concern (e.g. self-pause on `document.hidden`), not a reason to
unmount on mode.

Live consumers: home `UsageBar` and the `EventSnifferChip` trace heartbeat
(`ui/src/pages/home-landing/HomeLanding.tsx`).

### `ViewSwap` + the slot pattern — different arrangements

When the two modes lay the same controls out differently, do **not** branch
inside one component with scattered `isAdvanced &&`. Instead:

1. A **stateful container** runs all hooks/handlers and builds each control once
   into a named **slot** (a `ReactNode`).
2. Two **thin presentational layout components** receive the slots and arrange
   them. They contain zero logic.
3. `<ViewSwap advanced={…} standard={…} />` renders exactly one, off
   `useIsAdvanced()`.

```tsx
// container builds slots ONCE (all hooks already ran above)
const title = <span className="truncate">{entity.name}</span>;
const actions = <EntityActions entity={entity} />;

<ViewSwap
  advanced={<FullHeader title={title} actions={actions} />}
  standard={<CompactHeader title={title} />}
/>
```

The same `title` node is handed to both layouts — one node, two
arrangements. Nothing is rebuilt or refetched on toggle.

## Worked example — the interactive tab header

`ui/src/components/terminal/interactive-terminal/ProcessToolbar.tsx` is the
stateful container; `InteractiveTabHeader.tsx` is its ONE layout. The header is
the slot pattern without the swap: it no longer differs by tier, so there is no
`ViewSwap` — what differs is decided by which slots the container fills.

| Slot | Content | When |
| --- | --- | --- |
| `leading` | + New (`NewSessionPill`): a new chat, or in a Vibe workspace a new build | always (an embedded terminal puts its Restart here instead) |
| `title` | entity title, centered, with `RestartButton` beside it on the terminal **surface** | not embedded |
| `right` | source chips, then Close, then `SessionAnchor`: Fork \| Vibe switch (`SessionSurfaceSwitch`), then `SessionActionsMenu` (session info, transcript, assets, restart, Debug, open terminal, worktree, commit & merge, export) | Fork, Vibe and the nav-out menu items: not embedded; Close: embedded only |

Notes:
- The bar is the same in every mode, Vibe open or closed: a Vibe workspace draws
  this same `ProcessToolbar` over its session pane (the `workspace` prop), and
  its New starts a new build.
- Restart beside the title and the menu's Debug row follow the **surface**, not
  the developer-mode switch: they are about the xterm, so they show on every
  terminal (a tab on the terminal surface, a workspace's terminal pane, an
  embedded terminal) and on no chat.
- Terminal | Chat is not in the bar: it is `SessionRunsAsSwitch`, two joined
  segments in the bottom ribbon beside the quick prompts note (in Vibe's chat, which
  has no ribbon, in the composer). A pick is also what the next new chat opens in
  (`newSessionViewMode`); Vibe's own New stays a Vibe chat.
- Share + Bookmark are deliberately absent — the top navigation bar already
  carries them.
- The restart-required signal is on the session actions **button**, so it is
  visible with the menu closed.
- A menu whose items open a dialog or popover is **non-modal**
  (`<DropdownMenu modal={false}>`), and a popover opened from an item opens on
  the menu's close event (`onCloseAutoFocus`), not on the item's select.

## Testing recipe (debugMCP)

View mode is driven by globals the test can flip directly — no UI clicking
needed to set state:

```js
// drive the mode (re-renders live, no reload)
browser_evaluate: () => window.setView('vibe')
browser_evaluate: () => window.setView('standard')
browser_evaluate: () => window.setView('advanced')
browser_evaluate: () => window.setView('dev')
browser_evaluate: () => window.setDev(true)     // enter Dev
browser_evaluate: () => window.setDev(false)    // exit Dev → Advanced
browser_evaluate: () => window.setDev()         // toggle Dev ↔ Advanced
browser_evaluate: () => window.getView()
browser_evaluate: () => window.getDev()
browser_evaluate: () => document.documentElement.dataset.view   // 'vibe' | 'standard' | 'advanced' | 'dev'
```

Assertions:
- Snapshot `[data-testid="process-toolbar"]`; in Standard it contains only the
  Share pill + favorite star and is right-aligned; in Advanced it also has the
  debug dropdowns, restart, `[data-testid="entity-actions-export"]` (now in the
  right group), fork, session info, etc.
- No-layout-shift surfaces (home `UsageBar`, sniffer chip): capture
  `getBoundingClientRect()` of a stable sibling (e.g. the search bar) before and
  after toggling — it must not move.
- Also exercise the real control (footer **View** pill, `data-testid="view-toggle"`)
  to confirm the user path, not just `setView`.

## Checklist for gating a new surface

1. Decide the visibility rule:
   - Visibility-only (`AdvancedOnly` or `DevOnly`)? 
   - Arrangement differs (slots + `ViewSwap`)?
   - Don't reach for slots if a wrapper suffices.
2. Read the mode with `useIsAdvanced()` (for Advanced+Dev) or `useIsDev()` — never re-read `localStorage`.
3. Keep **all** hooks above the gate; never make a hook conditional on mode.
4. For `AdvancedOnly`/`DevOnly` in a fixed layout, keep `reserve` (default) so siblings don't shift; use `reserve={false}` only in flow layouts.
5. Add a `data-testid` and a row in the relevant mode×slot table; cover it with a debugMCP `setView` / `setDev` assertion.

## Decision log

- **4-tier hierarchy: Vibe ⊂ Standard ⊂ Advanced ⊂ Dev.** `useIsAdvanced()` returns true for both Advanced and Dev, enforcing the hierarchy by construction. New consumers can use `useIsDev()` for Dev-specific gates, or `useIsVibe()` for the creator workspace. Migration from the old separate `devMode` boolean is automatic (one-time `localStorage` swap on startup).
- **Labelled by surface, not by rank.** The selector reads Vibe / Chat / Terminal / Dev while the persisted values stay `vibe`/`standard`/`advanced`/`dev`. Users pick a surface; the hierarchy is an implementation detail that only gate authors need.
- **No-arg `setDev()` toggles Dev ↔ Advanced.** Developers use `window.setDev()` to toggle dev mode without reaching the console to type true/false. Non-developers never see Dev mode in the UI (normal users don't have access to the 3-state footer pill cycle).
- **Reserve-by-default (visibility:hidden) over unmount.** A View toggle should feel like flipping a skin, not reflowing the page. Reserving space keeps it shift-free; `reserve={false}` is the opt-out for flow layouts. (The footer trace-heartbeat and UsageBar shipped this way.)
- **Vibe is a layout, not a transport (2026-12-05).** A workspace shows its session on whichever transport it is on; Terminal | Chat is picked inside it as a request to the session. Considered and rejected: a `pane=` option in the address. A workspace spans its host address and every child address, about ten navigation builders write those addresses from scratch and a tab row stores no options — one builder dropping the option makes the screen ask for the chat, which ends the PTY (the `chatMode` failure, reverted 2026-07-28). The session already stores the one fact needed (`pty_mode`). This is not the one-way latch of FLOWPAD-2105: that drew a chat over a PTY nobody could see; here the pane IS the terminal, and Chat is one click away in every layout. Known and left: a Chat or Terminal TAB address still states a transport, so Back to a Chat-tab address returns the session to chat.
- **Entering Vibe shrinks the session into the side pane, leaving grows it back; every other switch glows (2026-12-16).** The user's own switch across the Vibe boundary (`animatesModeSwitch`) navigates with React Router's `viewTransition`, and `.session-window` (`index.css`) names the full-size session and the workspace's pane as one window, which the browser moves and resizes while the rest cross-fades. The router replays it on Back/Forward. Chat ⇄ Terminal stays instant and keeps the window-edge glow. Only that window moves; scaling the whole page made the unchanged top bar and rail double up.
- **One global flag, not per-surface toggles.** View mode is a single mental model for the user and a single read path (`useIsAdvanced`, `useIsDev`) for devs. A per-tab/per-surface toggle was rejected as a second concept to manage.
- **Slots + two layout components over boolean props into one layout.** A single component with `isAdvanced &&` sprinkled through its JSX drifts toward forked logic and accidental conditional hooks. Splitting "build the controls" (stateful container) from "arrange the controls" (presentational layouts) keeps the skin rule enforceable by construction.
```
