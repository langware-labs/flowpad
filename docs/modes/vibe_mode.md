---
id: 697610b8-0605-4836-b448-d137e239d0c7
title: Vibe Mode
---

# Vibe Mode — the creator-first workspace mode

Vibe is the lowest tier of the **View mode** skin system (`Vibe ⊂ Standard ⊂
Advanced ⊂ Dev`, see [View Modes](../viewmodes.md)). It is a **Lovable-style
creator surface**: a centered "what do you want to build?" prompt that opens a
persistent **side chat next to a live "display"** — a web browser showing the app
the agent builds.

Vibe is a workspace presentation over the existing app, not a parallel asset
system. It reuses the standard URL, loaders, tabs, chat, viewers, and process
lifecycle. An asset or file can transition in place from Standard into a
target-specific Vibe chat while keeping the same content surface mounted.

> **Read the non-negotiable architecture below before touching Vibe.** The whole
> point is that Vibe drags no baggage into the shared surfaces.

## Architecture (non-negotiable)

1. **A Vibe session is a HOST tab.** It lives at `/dock/vibe/agentic_process-<id>`,
   an address that implies the Vibe mode (`data-view="vibe"` on `<html>`), and it
   hosts its own nested tabs one level deep. Its `tabHash` folds onto the process's
   shell identity, so one process is ONE `Tab` row in every mode, and it reuses the
   shell loaders. Old `?viewMode=vibe` process URLs redirect to it once. See
   [Tab Management → Host tabs](../tab-management.md#host-tabs-nested-tabs-one-level-deep)
   and [Vibe Display surface](../tabs/display.md) §3.
2. **Navigation stays URL-first.** Entering Vibe changes only the current dock's
   `viewMode` option. A `flow show` target is an ADDRESS: the workspace navigates
   to the target's own dock carrying `host` + `activeDisplay=1`
   (`openActiveDisplay`), and that dock's loader is the only context writer. See
   [Vibe Display surface](../tabs/display.md) §3.
3. **No baggage.** The display renders the shown target through the **existing**
   dock and viewer for it (`ContentPanel minimalChrome`); a running app is a
   `ServiceEndpoint` addressed by the APP dock. No prose port-sniffing, no
   viewer-specific override props.
4. **MCP UI is a shown file target, not a Vibe URL.** A `.mcp.html` file shown
   with `flow show file` is addressed by its file dock like any shown file,
   rendered by `McpAppPreview` (via `AssetEditorRouter`), read through a `ui://flowpad-local/...` MCP resource URI, and
   hosted in the backend sandbox proxy. See [MCP UI Architecture](../mcp-ui.md).
5. **One stable asset host.** Asset/file docks render through
   `AssetVibeWorkspace` in both modes. Standard collapses the chat panel; Vibe
   expands it beside the unchanged `ContentPanel`. This preserves editor
   identity and dirty buffers across the transition.

## What Vibe changes

Everything Vibe touches lives in the UI layer. Concretely:

1. **Theme** — the `[data-view='vibe']` token block in `index.css` (hub palette,
   blue accent, hero glow, Plus Jakarta Sans).
2. **Layout / chrome** — a centered VibeHome empty state, the process
   chat↔Display split, and the asset chat↔content split. The shared left rail
   retains its reserved footprint in every mode.
3. **Vibe is a TAB** — once a prompt is sent, the session opens as a Vibe tab
   (`/dock/vibe/<process>`) under the global tab strip, beside any other tabs
   (terminals, documents, other Vibe tabs); its own nested strip (the Display
   square + its children) sits inside it. Only the Vibe home (the hero prompt,
   and the no-process pane) is tabless. On the curated `VIBE_CREATOR_SURFACES`
   ViewTypes (`content-panel.tsx`) Vibe still drops the left navigator.
   The strip's "+" opens tabs BESIDE the Vibe tab: "New Vibe" goes to the Vibe
   home, an agent opener starts a chat/terminal in the user's last non-Vibe mode,
   and a terminal or a chip click is top-level (`NavigationCommitOptions.topLevel`,
   never adopted into the Vibe tab on screen). The skin follows the active tab;
   only an explicit mode switch plays the glow.
4. **Assets tabs keep their Standard structure** — opening an Assets tab in Vibe
   renders the same Standard asset catalog and navigator, so a deep-linked asset
   can expand its type and select its row. The Vibe skin may change the surrounding
   chrome, but it does not remove rows from an already-open Assets tab. Advanced-
   and Dev-only types remain gated at their normal tiers.

That is the whole surface area. See below for what it explicitly does not touch.

## Entering and leaving Vibe

One mechanism on every site — one control, one hook, two navigation calls.

- **The switch.** `VibeSwitch` (`ui/src/components/view-mode/VibeSwitch.tsx`,
  `data-testid="vibe-switch"`, `data-state="in|out"`) is icon only, in the same
  place on a session tab and on a file tab. Out of Vibe it is the wand,
  "Enter Vibe mode"; in Vibe the same slot is the exit icon, "Exit Vibe mode".
  A screen has ONE exit: inside Vibe a file carries no switch of its own. A vibe-only
  agent's bar draws no switch in Vibe, so there the exit is the "Vibe mode" row in the chat's settings.
- **The hook.** `useVibeSwitch(target)` → `{ inVibe, busy, toggle, label, Icon }`.
  `inVibe` is read from the URL (a Vibe host dock, or a dock hosted by one) —
  never from a store, and never from the view mode (a document with no mode
  stated reads as the Vibe skin).
- **The calls** (`NavigationActions`):
  - `enterVibe({ processId })` — the session becomes its Vibe host tab
    (`DockPointer.forVibeSession`, the one spelling of that address).
  - `enterVibe({ doc })` — the latest chat about the document, else a new one,
    with the document as its nested tab. The tab the document was on moves in
    with it: one document, one tab. It answers that chat's id; `useAskDocChat`
    sends a prompt there (a statements block's Analyze button).
  - `enterVibe({ link, source, host })` — a link's "Open in Vibe".
  - `exitVibe(processId)` — the session's own tab, in the mode it runs as (a
    terminal for a PTY session, a chat for a headless one — derived from the
    process, never passed by the caller).
  - Commands that explicitly enter or exit Vibe act on the current session.
    Chats, Recent and live-session links resume the selected session as saved.
    Answering a terminal question uses the session’s existing terminal pane.
  - The addresses are spelled once, in `DockPointer`: `forVibeSession(id)` (a session
    in Vibe), `vibeHome()` (the tabless home), `dock.nestedInVibe(host)` (a tab inside
    a Vibe). A plain terminal inside a Vibe opens through `openShellInVibe` /
    `openNewShellInVibe`.
- **Leaving and returning.** An explicit exit moves open children beside the session.
  If a top-level copy of the same file already exists, it stays in place and the
  workspace keeps its association. Explicit re-entry restores the remaining members.
  A child deliberately closed or dragged out stays out. Browser history can move
  between documents without undoing the explicit layout choice.
- **A session tab's `vibe_mode`: `on`, `off`, `auto`** (`Tab.vibe_mode`, stored on the
  session's tab row). It answers one question — where does a new child tab of this
  session go?

  | `vibe_mode` | The tab is | A new child goes | Who changes it |
  |---|---|---|---|
  | `on` | a Vibe tab | inside the Vibe | the user (exit → `off`) |
  | `off` | a plain session tab | a top-level tab beside it | the user (enter → `on`) |
  | `auto` | a plain session tab | inside — and the tab becomes Vibe, `on` | the system, once |

  `auto` is only where a tab starts (one opened straight in Vibe starts `on`); nothing
  returns to it. The backend checks the saved revision before applying a switch.
  Automatic entry is allowed only while the session is still on `auto`.
  - **the agent shows something** — `show_placement` answers `enter` for an `auto` tab,
    and `use-show-target-listener.ts` (`enterVibeForShow`) follows: on screen, one
    navigation to the item inside the session's Vibe; in the background nobody's
    screen moves — the row becomes a Vibe tab (`makeVibeTab`) and the item its child.
  - **the user opens something from inside that chat** (a file chip, a link) —
    `navigation.openFromSession(processId, dock)`. An open from anywhere else (the
    rail, search, the strip) is not that session's child and leaves `auto` alone.
  The switch shows it: `data-vibe-mode="auto|on|off"`, and in `auto` the tooltip says
  the tab opens by itself on the first item.
- **Vibe is the default.** `preferences.ui.view_mode` defaults to `vibe`
  (`ts_sdk/src/preferences/prefRegistry.ts` — the ONE place the default lives).
- **VibeHome** is the empty state: a centered hero + the `SessionInput` prompt.
  It is the `vibe` branch of a `VibeSwap` in `HomeLanding.tsx`. The strip's "+" →
  "New Vibe" goes there.

## The Vibe button

**"Do this with a chat", on any screen.** `VibeButton` (`ui/src/components/vibe-button/`) opens Vibe with a chat that already
knows where it was opened and what its job is, and the screen to work in beside it. A screen says only what is its own
(`VibeTask`):

```tsx
<VibeButton
  title={t`Automate messages like this`}
  about={[messageId]}                                        // what it was opened on; the first says which project
  task="Use the auto-stream-inbox skill to automate messages like …"
  beside={DockPointer.forAutomations({ creating: 'message', tag })}   // any screen: it is a DockPointer
  ask={t`What should happen with messages like this?`}        // the empty chat's question
  chatKey={`automate:${message.id}`}                          // the same key opens the same chat again
/>
```

- **The chat is told** (`vibeTaskInstructions`, its standing instructions) the view, address and entity it was opened from,
  what it is about, what is beside it, and the task. **Ids only**: a title or a message is someone else's text. What the user
  wants to achieve is their first message; a caller that already has it passes `request`, sent as "To achieve: …".
- `agent` names an agent that comes with Flowpad (`agent: 'icon-builder'`): the chat is opened as that agent (`Agent.use` with a
  `SessionStartSpec`), which asks its own first question. When it is off or missing, the plain Vibe chat opens with `ask`.
- `contextData` is what the page beside the chat finds on it (`context_data`).
- **The chat runs in the project of `about[0]`**, and is listed with it
  ([Starting work on an item](../interface/agentic-process.md#starting-work-on-an-item)); with no project there, the person is asked.
- `firstMessage` is for a button that is the whole request (Explain the result): what a new chat is told at once, and its files.
- **Nothing runs on the click.** The chat is created, or found by `chatKey` (the process's `context_key`), and waits.
- `beside` opens as the chat's child tab (`openDocInChat`) and is its first `last_shown`, so a reload finds it again. Without
  `beside` it is a plain Vibe chat.
- `blocked` disables the button and is its reason on hover ("Save the tag first"): use it when opening the chat would lose
  something on the page.
- `useVibeTask(task)` is the same click for a control that is not a button (a menu row, a page's own ideas:
  `open(request)`). `available` is false where no session can run (the hub): offer nothing there.
- **The page and its chat work on the same thing** (`ui/src/hooks/use-chat-beside.ts`): `useChatBeside()` is the chat a page is open
  beside, `useTellChat(chat, state)` tells it what the page shows. The message automation page is the first
  (`docs/automations.md`).
- A page that holds edits in progress declares `updatesItself` in `VIEWER_REGISTRY`: it follows its data by itself, and is
  not rebuilt when the agent's turn ends.

## Asset/file → Vibe

Asset-origin Vibe is target-specific:

1. The normal asset URL loader materializes or reuses its tab.
2. The cold-parent resolver derives the exact target (resolved entity TypeId,
   otherwise compute-node VFS path), finds the newest Chat with the same
   `project_id + target_typeid_str`, or creates a headless Chat.
3. The asset tab adopts that process tab as `parent_tab_id`.
4. `FlowPage` keeps `AssetVibeWorkspace` mounted and expands the chat panel over
   280 ms (`prefers-reduced-motion` disables the transition).
5. The first prompt carries a one-shot context naming the exact active
   TypeId/path. Update/refactor requests therefore apply to the original asset.
6. `flow show` of a created or related asset materializes and focuses another
   child tab while the parent Chat remains authoritative.

Backend transcript flushes emit `file.write` for every file type and schedule a
deduplicated reindex batch immediately. The workspace bridges that event into
the canonical FS cache invalidation channel. Clean Markdown/source/HTML/media/
PDF viewers refresh while the turn is running; dirty local editor buffers are
not overwritten.

## The build flow

1. On VibeHome submit, `handleVibeSubmit` (`HomeLanding.tsx`) creates a **headless
   chat** `AgenticProcess` (`ComputeNode.createProcess({ processType: Chat,
   loadFlowpadAssistant: true, outputFormat: 'stream-json', targetVfsPath:
   project-<id> })`), sends the message **verbatim**, and navigates via the
   standard `navigation.openShellProcess(id)`.
   - `loadFlowpadAssistant` mounts the **web-app-builder** skill (via `--add-dir`)
     so "build me a web app" scaffolds a running dev server.
   - The message is sent verbatim — no forced build nudge — so "hi" is just a chat.
   - `embedVibeSubagent` embeds the persona that carries the `flow show` contract:
     the **SubAgent** `vibe` (`.claude/agents/vibe.md`, `scope: system`) — NOT the
     launchable **Agent** of the same name (`agentic-assets/agent/vibe/agent.md`),
     a ~20-line haiku front in the internal-agents family. Two assets, one word;
     resolving by bare name picked the wrong one and every session ran a generic
     "you are the project assistant" prompt, presenting deliverables with
     `open <file>` into the user's browser instead of `flow show`. Verify a
     session by its materialized `CLAUDE.md`: it must read *"You are the 'vibe'
     agent"*, not *"the 'agent' agent"*.
2. `resolveDockLayout` (`ui/src/navigation/dock-layout.ts`) answers
   `VIBE_WORKSPACE` for `isVibe` + a resolved workspace session, and `flow-page`
   renders the **VibeWorkspace** split instead of the single content panel.

## The workspace (side chat + display)

`ui/src/pages/flow-page/vibe-workspace.tsx` — a `ResizablePanelGroup`:

```
[ EntityExecutionPanel (chat, ~36%) | Display (~64%) ]
```

- **Chat** is the existing agentic-process chat UI. Process-home sessions use
  their existing target; asset-origin sessions are keyed by the exact
  `target_typeid_str`. The standard New/Recent session controls remain present.
- **Display** renders the URL: on a shown target's address (or a child tab) it
  mounts `ContentPanel minimalChrome` for that dock, so every target uses its own
  standard viewer. On the bare process URL it falls back to the stream `focus`
  (`CodeEditor` / `DiffViewer`), then to the starter prompts.
- **Display selection:** an explicit `flow show` navigates the workspace to the
  target's address (`openActiveDisplay`). A reload restores the last one once per
  browser session through the loader's `restoreDisplayRedirect`, which reads
  `context_data.last_shown`. Stream focus is only the fallback for code/diff
  noise on the bare process URL.
- **A running app is an address:** `flow show webapp --port <p>` registers the
  server as a `proxy` route (`port-<p>`) of the project's placement's `app` proxy
  and the display NAVIGATES to its APP dock
  (`/dock/app/service_endpoint-<id>?route=port-<p>`), like every other
  shown target. Stream focus never carries a port into the display any more.

### The live preview plumbing

`flow show webapp --port <p> → service_endpoint-<id> + route → APP dock → AppDisplayViewer →
PersistentIframe → direct-url (localhost:<p>, or the box's audience door `https://<AUDIENCE_PORT>-<box>.e2b.dev/<route>/` in a sandbox)`:

- `useAppDisplay` resolves an app address (a proxy and its mount, an artifact, a
  webapp asset) to the routes serving it here (`ServedApp`): a `proxy` route is
  the `dev` runtime, loaded at its `direct-url`; a `static` one is `served`,
  loaded through `service_endpoint/<id>/service/<mount>/`.
- `WebappDisplay` diagnoses a failing app through the endpoint's `probe` (it dials
  the port from the machine the app runs on) and hands the fixer the endpoint.
- When a WEBAPP artifact is received through a git-backed share, the artifact row
  is a declaration plus `GitOrigin`, not a copied sender path. Opening it first
  resolves the checkout via `resolve-git-location`; if the repo is missing, the
  generic git setup wizard opens and returns the local checkout/project before
  the preview proceeds.

### MCP UI plumbing (shown `.mcp.html` files)

MCP UI uses the same `flow show` pin as other display targets, but it renders
through a dedicated MCP Apps host instead of the webapp preview:

`flow show file <path.mcp.html> → openActiveDisplay → file dock (host +
activeDisplay) → AssetEditorRouter → McpAppPreview → @mcp-ui/client → backend
sandbox proxy`

The process stays the workspace host. The shown file path becomes an
internal `ui://flowpad-local/...` resource URI; that URI is resolved through
`onReadResource` and `FSRef`, not through browser navigation. The iframe itself
loads `/mcp-sandbox/sandbox_proxy.html` from the backend origin and receives the
guest HTML through MCP Apps JSON-RPC. Submissions come back as `ui/message` and
are delivered to the same `AgenticProcess` as a prompt once the process is idle.

## Agent intro row

A session opened AS an Agent (`useLaunchingAgent` resolves it from the
process's deployment) shows the agent's `intro` as its first message, above the
transcript, in Vibe and Standard only (`AgentIntroMessage`, mounted by
`EntityExecutionPanel` and `SimpleChatPane`). It is presentation: nothing in
the stream, nothing on disk, nothing the model reads. Advanced/Dev omit it so
the raw transcript stays faithful. Project agent auto-launch (see
`docs/agents-management.md`) lands here too, with the queued prompt as the first
real user turn.

## Theme (hub palette)

`[data-view='vibe']` in `ui/src/styles/index.css` re-skins every shadcn primitive
via CSS tokens with zero component edits. It matches the **hub micro-app**, not
Lovable:

- **Neutral near-black canvas** (no warm tint).
- **Hub brand blue** (`#0f52d7`/`#3474fa`) as the only accent (`--primary`,
  `--ring`).
- **Subtle blue radial hero glow** (`.vibe-hero-gradient`, mirroring the hub's
  `ParallaxBackground`) — not a multi-hue Lovable wash.
- Display font **Plus Jakarta Sans**, lazy-injected only on first Vibe activation
  (`ensureVibeFont` in `view-mode-context.tsx`) so non-Vibe users pay no
  render-blocking font fetch.

## Reused primitives (no forks)

`EntityExecutionPanel` (chat + image paste + session history), `WebappViewer` /
`CodeEditor` / `DiffViewer` (display), `useViewerStore` / `useCurrentArtifacts` /
`useAppDisplay` (viewer wiring), `SessionInput` (home prompt), `VibeSwap` (the
Vibe-tier analog of `ViewSwap`/`AdvancedOnly`), the `ServiceEndpoint` actions, and
the `ViewToggle`. Image paste is wired at the `EntityExecutionPanel` layer, so it
works in the Vibe chat and every other `EntityExecutionPanel` consumer.

## Process semantics are unchanged (verified)

Vibe does **not** leak below the UI layer. The build session VibeHome seeds is an
ordinary headless chat process:

- `handleVibeSubmit` (`HomeLanding.tsx`) calls the **standard**
  `ComputeNode.createProcess({ processType: Chat, loadFlowpadAssistant: true,
  outputFormat: 'stream-json', targetVfsPath: project-<id> })`. Every argument is a
  general `createProcess` option used elsewhere in the app — none is Vibe-specific,
  and none is read off the view mode. It then sends the message verbatim and
  navigates via the shared `navigation.openShellProcess(id)`.
- The backend has **no** concept of Vibe. No spawn path, default, or lifecycle
  branch keys off view mode; the backend `ViewMode` enum doesn't even contain
  `vibe`.
- Headless↔PTY toggling, resume, session history, and process lifecycle are the
  shared `EntityExecutionPanel` / agentic-process machinery, identical to Standard.
  The Vibe-specific wiring is the display navigation (`openActiveDisplay`, a URL
  write like any click) and `useVibeFocus` reading the agent's `focus` stream for
  the bare-process fallback — neither touches the process (principle #2).

**Conclusion:** Vibe is still built from shared primitives, but asset-origin
workspaces intentionally add target-specific process grouping and live
invalidation below the visual skin. They do not fork asset viewers or loaders.

## What Vibe deliberately does NOT do (scoped-out / follow-ups)

Concurrent manual and agent edits to the same dirty buffer do not yet have merge
or conflict UX. Live invalidation deliberately preserves the dirty buffer.
Projectless asset entry also requires a project before a Chat can be created.

## Key files

| Concern | File |
| --- | --- |
| View-mode tier + `data-view` + lazy font | `ui/src/contexts/view-mode-context.tsx` |
| Layout swap primitive | `ui/src/components/view-mode/VibeSwap.tsx` |
| Enter / exit: the switch and its hook | `ui/src/components/view-mode/VibeSwitch.tsx`, `use-vibe-switch.ts` |
| Enter / exit: the navigation calls | `ui/src/navigation/NavigationActions.ts` (`enterVibe`, `exitVibe`) |
| Enter / exit: what happens to nested tabs | `flow_sdk/builtin/tab.py` (`_carry_children_out`, `_adopt_children_back`) |
| The Vibe button | `ui/src/components/vibe-button/VibeButton.tsx`, `open-vibe-task.ts`; `ui/src/hooks/use-chat-beside.ts` |
| Theme (hub palette + gradients) | `ui/src/styles/index.css` (`[data-view='vibe']`) |
| VibeHome + build submit | `ui/src/pages/home-landing/HomeLanding.tsx` |
| Layout rule (workspace vs home vs content) | `ui/src/navigation/dock-layout.ts` (`resolveDockLayout`); `flow-page.tsx` renders it |
| Show → navigate / reload restore | `ui/src/navigation/open-active-display.ts`, `ui/src/routes/loaders/load-shell.ts` (`restoreDisplayRedirect`) |
| The chat↔display split + focus reader | `ui/src/pages/flow-page/vibe-workspace.tsx` |
| Stable asset chat↔content host | `ui/src/pages/flow-page/asset-vibe-workspace.tsx` |
| Asset classification and process target | `ui/src/navigation/content-asset-dock.ts` |
| Host identity in the URL | `ui/src/navigation/DockPointer.ts` (`HOST_PARAM`, `withHost`), `ui/src/navigation/NavigationActions.ts` (sticky carry) |
| Rail-resume chat lookup | `ui/src/pages/flow-page/vibe-process-resolver.ts` |
| Live file revisions | `ts_sdk/src/stores/fsStore.ts`, `ui/src/hooks/useFS.ts` |
| MCP UI host for `.mcp.html` display targets | `ui/src/components/mcp-app-preview/McpAppPreview.tsx` |
| MCP UI resource and sandbox helpers | `ui/src/lib/mcp-app-resources.ts`, `ui/src/lib/mcp-sandbox.ts` |
| Curated chrome-less surfaces | `ui/src/pages/flow-page/content-panel/content-panel.tsx` (`VIBE_CREATOR_SURFACES`) |
| Chat (leadingSlot, image paste) | `ui/src/components/entity-execution-panel/EntityExecutionPanel.tsx` |
| App display (APP dock) | `ui/src/pages/flow-page/app-display-viewer.tsx` |
| App address → endpoint → iframe src | `ui/src/hooks/flow-hooks/useAppDisplay.ts` |
| Port → endpoint registration | `flow_sdk/builtin/webapp_placement.py` `register_dev_endpoint` |
| web-app-builder skill | `flow_sdk/system_projects/flowpad_assistant/.claude/skills/web-app-builder/` |

## Gotchas

- **Chat targets must match the entry surface.** VibeHome uses the id-based
  Project TypeId. Asset-origin Vibe uses the resolved asset TypeId or canonical
  compute-node VFS path. Do not substitute `project-@local` for either.
- **Preview reliability depends on the agent emitting the `flow-result` artifact.**
  The prose port-sniffer was deliberately removed; if the preview stays empty, the
  fix is skill/prompt compliance, not re-adding a sniffer.
- **The `h-9` aligned header is scoped to `leadingSlot`**, so other
  `EntityExecutionPanel` consumers keep their content-sized header.
</content>
