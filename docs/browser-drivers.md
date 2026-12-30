---
id: a6481919-df9f-4cbb-a089-73fc45f6be5d
tags:
- browser_drivers.kind
- browser_drivers.choice
- browser_drivers.menu
- browser_drivers.cli
---
# Browser drivers

A session uses **the browser selected on this computer**, unless the person orders another for
that session or its launch names one. A **browser** is one browser app and one profile of it, named
by its id, `<app>:<profile>` (`chrome:Profile 2`). A **browser driver** is the way a browser is
reached. It is a folder, `agentic-assets/browser_driver/<name>/`, shipped with Flowpad:

| File | What it is |
|---|---|
| `browser_driver.json` | the manifest (`BrowserDriverSpec`, `flow_sdk/schema/data_spec/browser_driver_spec.py`) |
| `instructions.md` | the driver's own lines in what a session using it is told |
| `agentic-assets/webapp/editor/` | its editor (three files; the behaviour is the SDK's `mountBrowserEditor`) |

The loader (`flow_sdk/core/browser_drivers.py`) reads the folders; the launch, the footer menu and
the editor ask the manifest.

## Shipped drivers

| Name | Title | Workers | How it reaches a session | Window | In the list |
|---|---|---|---|---|---|
| `extension` | Chrome extension | claude | the worker's own `--chrome` switch | the user's Chrome, one row per profile | yes |
| `chrome_debug` | Chrome debug | all | MCP server `chrome_debug` | Chrome Canary on port 9222; one already running there is reused | yes |
| `agent` | Flowpad integrated browser | all | MCP server `agent_browser` | Flowpad's own, a free port | no |

**The internal browser** (`agent`, `listed: false`) is in no list and no form and cannot be
selected. It runs only when it is named: a person's order for one session
(`flow browser select chrome:agent-default`), a launch that names it, or `flow browser window`
(what the real-browser skill uses). Nothing falls back to it.

## The manifest

| Field | Meaning |
|---|---|
| `workers` | the supported workers by vendor key (`claude`, `codex`, `copilot`, `opencode`, `deepagents`); `*` is every other worker. Each entry: `attach` (`mcp_server` or `harness_extension`) and `setup` (what a person does first, for that worker). A worker with no entry is unsupported: its session has no browser. |
| `mcp` | the server a session gets: `name`, `command`, `args`. Never name it `browser`: Copilot's model API reserves that namespace and refuses the whole turn. Templates over the config plus `{python}`, `{driver}` and `{browser}` (the session's browser, by id); a value fills one argument. |
| `managed` | Flowpad starts and owns the window, on a profile of its own (`flow_sdk/core/agent_browser.py`). |
| `listed` | its browser is in this machine's list and can be selected (default true). |
| `apps` | the browser apps a managed driver may run (`chrome`, `edge`, `brave`, `chromium`, `canary`). |
| `probe` | how availability is read without starting anything: `cdp` or `extension`. |
| `config_fields`, `defaults` | what a person can set: `app`, `port`. |
| `tool_prefixes` | the tool names that mean "this session drove this browser". |

## Which browser a session gets

One rule, `browser_choice.decide`, read at every launch. A choice is a browser's id, nothing else.

| Source | Who decided | Where it is kept |
|---|---|---|
| `user` | the person ordered it for this session (`flow browser select`, a click in the menu inside a session, the session's [browser line](#a-sessions-tab)); `none` = they removed its browser | `context_data["browser"]`, `browser_source: user` |
| `launch` | the launch context named it: a message channel read through a page names its own | `context_data["browser"]`, `browser_source: launch` |
| `tab` | the session was given a tab there before anything else named one ([A session's tab](#a-sessions-tab)) | `context_data["browser"]`, `browser_source: tab` |
| `selected` | the one browser selected on this computer | `preferences.browser.selected` |
| `none` | no browser | nothing |

- The first launch pins what it decided on the session (`keep_choice`), so a later change of the
  selected browser never moves a session to another browser.
- **Nothing falls back to another browser.** A browser that is gone from this machine, is not set
  up, or that the session's worker cannot use gives `none` with a `reason` (`nothing_selected`,
  `not_on_this_computer`, `setup_required`, `worker_cannot_use`, `removed`). Such a session gets no browser
  switch and no browser MCP server, and nothing is pinned, so its next launch decides again.
- A browser no list shows may be named only by `user`, `launch` or `tab`.

Stored values written before this rule are read, never migrated: the old kind form
(`chrome.extension.name.Profile 2`) names the same browser (`browser_id_of`); a driver's name, or
the internal browser, as a session's or the computer's choice names nothing; what was kept per
project (`preferences.browser.pick`) reads as the selected browser only when every project named
the same listed browser. A `project_manifest.json` that still has a `browser` key loads, and the
key is dropped.

## What a session is told

The `BROWSER` layer of the system prompt (`system_prompt.browser_layer`) is one block: the
session's browser by name and id and who decided it, the `flow browser` rules
(`instructions/browser.md`), then the driver's `instructions.md`. A session with no browser is told
why and the one thing to hand the user (`instructions/browser_none.md`): `! flow browser setup`
opens the browser they used last so they can name it.

## A channel read through a browser

A message channel read in a signed-in page (LinkedIn, WhatsApp Web, Telegram Web) is a connector of the `agent` data driver
(`agentic-assets/data_driver/agent/`, `CONNECTOR_PROFILES` row with `browser=True`). To a person it is
a channel like any other: the driver offers it as a tile of its own in "Add a channel" (`offers` in its
manifest), whose form asks for the browser alone. The form offers this machine's list — the browsers
that are set up — so the internal browser is never offered. The source's config names its browser
(`browser`: a browser's id); the worker's launch names it as the session's own
(`context_data["browser"]`, source `launch`), so the selected browser never replaces it.

- The source refuses to run when its session did not get that very browser (`require_browser`,
  `wrong_browser`): any other browser would read another account's inbox.
- A source saved on a driver's name or on the internal browser is refused until a browser is picked.
- A page shows no message id and a time to the minute, so `page_batch.py` (run by the worker)
  builds each record's id from the conversation, sender, minute and words, and turns the page's
  local time into UTC. The reader and the sender both use it, so a sent message and its later
  read are one record. An edited message is a new one; a deleted one stays.
- The worker reports `no_browser` or `signed_out` when a person must act; both park the source.
- A connector whose profile names no send persona is read only (WhatsApp Web): a send is refused
  before a worker is spent. Its reader opens one-to-one chats only, keys each by the contact's phone
  number in digits (the API WhatsApp driver's key).
- Telegram Web reads and sends one-to-one chats. Each chat is keyed by the peer id its chat-list row
  links to (`#<id>`: the Bot API `chat_id`, the `telegram` driver's key), so groups (negative ids)
  are skipped unopened, and Telegram's own service chat (`777000`, login codes) is never opened.

### The channel's tab (`BrowserTab`)

A channel keeps ONE tab in its browser, reused run after run: a `BrowserTab` row
(`flow_sdk/builtin/browser_tab.py`), found by its browser and its owner (the data source's TypeId).
Its life is `open` → `init` → `ready` → `terminating`, and one module moves it
(`flow_sdk/core/browser_tabs.py`):

- **Before a run** (`give_tab` in the driver's transport): `acquire` finds the owner's tab, else adopts
  a tab already on the channel's site (`ConnectorProfile.page`) that no other owner holds, else opens one
  in the background (`Target.createTarget`, `background: true`). Other tabs of that site no one holds are
  closed — on a site that allows one tab (WhatsApp Web) they are dead anyway.
- **During the run** its session's browser tools see that tab only: the run hands the tab to its session
  (the session's tab file, below), and `agent_browser` attaches Playwright MCP through
  `one_tab_cdp`, which hides every other page. A tab with no live page (crashed, or unloaded by Chrome) is loaded again
  first; Chrome is started so that it unloads none for memory, and keeps drawing while the screen is off. The tab is current from the first call, so the run never
  selects a tab — selecting one calls `bringToFront` and raises the window over the person's work — and
  `browser_tabs` new / select / close are refused.
- **Show tab** on the channel's line shows that tab (`target`), and the line reads the row's `state`.
- One run at a time per tab: `takes_turns_on` is `<browser> tab on <site>`. Runs that ask at once (a read and a reply)
  still get the one tab: `acquire` answers one at a time per browser.
- **A read keeps chats unread** (`keeps_unread` on the connector's profile: WhatsApp Web and Telegram Web). These sites mark an
  open chat as read once somebody is at the page: it has focus (Playwright tells every page it has), or, on Telegram, the
  mouse moves or a key is pressed. A reading run gets its tab `quiet`: `one_tab_cdp` tells the page nobody is at it (no
  focus, no mouse movement, no keys; clicks work), before the page's own code runs (it is loaded once for that; told
  later is too late). A run whose tab cannot be made quiet does not read. LinkedIn's reads mark chats as read, and so does any read
  in the person's own browser, which Flowpad cannot tell anything.
- **After every run** of such a channel, a send too, the tab goes back to the channel's page (`put_back`): a chat left open would have
  the messages that arrive in it marked as read before the next read sees them.
- **Terminating** closes the tab and deletes the row. A tab that died between runs is re-found or opened
  again on the next run.
- A browser of the person's own (the extension driver) cannot be reached from here: its row only records
  the owner, and its worker finds the tab itself.

### A session's tab

Any session can be given a tab, and have it changed or taken away while it runs:

```python
from flow_sdk import browsers
browser = browsers.get_browser(selected_browser())          # a BrowserSpec
tab = await browser.create_tab("https://docs.google.com")  # a BrowserTab, ready, held by nobody yet
await process.use_tab(tab)                                 # the session holds it; the old tab stays open
await process.use_tab(new="https://…")                     # a new tab, held by the session
await process.use_tab(None)                                # no tab: its browser tools answer "no tab"
```

`flow process tab [<browser_tab id> | --new [URL] | --none]` does the same; with no argument it lists the
session's browser and its tabs, each with who holds it (`GET …/agentic_process/<id>/browser-tabs`).

- `use_tab` writes the tab's id to the session's tab file (`<execution>/browser_tab`), whose path every
  session's browser server gets (`FLOWPAD_BROWSER_TAB_FILE`). The server reads it before each tool call: a new
  tab re-attaches Playwright MCP through `one_tab_cdp` on the next call; an empty file answers "no tab"; no file
  (a session never given a tab) keeps the whole browser, as before. A channel's run writes the same file.
- `AgenticProcess(browser_tab=tab.id)` takes the tab on the session's first save, as `use_tab` would.
- A session that holds a tab stays in that tab's browser, even when this computer's selected browser changes. Only an
  order for that session moves it (`AgenticProcess.choose_browser`: the card, the footer menu, `flow browser select`):
  - The page its tab is on opens in the new browser at once — in the session's own tab when that page is still open
    there — and the old tab stays open. A browser of the person's own opens it in their window; its `BrowserTab` row
    only records the owner, and the worker works in a tab it opens itself.
  - `none` removes the browser: the session has none, and gets no tab, until the person picks one again.
  - A worker's browser tools are fixed when it starts, so a running terminal session needs a restart: `restart_required`
    (field `browser`) is on until then, and goes off when the browser it started with is picked again
    (`browser_choice.unapplied`). A chat session's next turn has the new browser.
  - Refused, with nothing changed: a browser this session cannot use, or one that did not open the page.
- Refused: a tab another owner holds (a channel's), a tab in another browser than the session's, a tab that is not
  open any more, and a new tab for a session that has no browser (one it cannot use is never replaced by another).
- A tab that is released, or closed in the browser itself (a browser restart closes them all), leaves the session with
  no tab: its tools answer that the tab is closed, and its card shows `No tab`. A deleted session closes the tabs it held.
- `AgenticProcess.refresh_tab()` (`POST …/agentic_process/<id>/refresh-tab`, the card's Refresh) reads the tab again: the
  row's address, site and title become the page's own, and a tab closed since is opened again, in the background, on its
  last address. A tab in a browser of the person's own cannot be read, so its card has no Refresh.
- The session's tab card, and the globe under its terminal, show it (`SessionTabLine`, the same `BrowserLineView` as a
  channel's line): the browser, `No tab` / `<site> · Opening the tab` / `<site> · Ready` / `Not running`. The site is a
  link that shows the tab, Refresh is the icon at the end; a button is there only when something is left to do (Add tab,
  Open, Restart, Pick browser).
  A click on the name lists the browsers its worker can use, Remove the browser, and the browser's tabs.

A session's browser server starts Flowpad's own browser when it finds it down. Each of these servers is a process of
its own, so one of them starts it (`start.lock` in that browser's folder) and the others use that window.

## Making a browser of Flowpad's own

`chrome_debug` comes with one browser. Any number can be made beside it, each with an empty profile and a
window of its own, so an account signed in there is in no other browser:

```python
from flow_sdk import browsers

burner = browsers.create_browser("Burner")    # canary:chrome_debug-burner; app="chrome" for another browser app
browsers.open_browser(burner.id, "https://web.telegram.org")
browsers.rename_browser(burner.id, "Test phone")   # the id stays
await browsers.delete_browser(burner.id)      # its window closes; its profile and the sign-ins are gone for good
```

`flow browser create | rename | delete` and `project.createBrowser | renameBrowser | deleteBrowser` (TypeScript)
do the same. It works with Flowpad stopped too.

- Making one neither opens nor selects it. It is a browser like any other from then on: a session, a channel and
  the menu use it by its id.
- Refused: a name another browser of the list has, and a browser app the driver cannot run or this computer has not.
  With no app named it runs the one Chrome debug runs, else the first of the driver's `apps` installed here.
- Only a browser made this way can be deleted. Its tabs go with it, and if it was the selected one nothing is selected.
  A channel that names it says it is not on this computer. A window that does not close (a page asks to stay)
  keeps the browser: nothing is deleted.
- Two browsers of Flowpad's own run side by side: every window, port, tab and session's tools is found by the
  browser's **id** (`flow_sdk/core/own_browsers.py`), and an id that names no browser here is refused, never
  answered with another one. `agent_browser.status(<id>)` has the port of one that is up; it changes at every start.

## Browsers and their state

`browser_drivers.list_browsers` builds the list (`BrowserSpec`), the same for every worker: the
driver that rides a worker's extension reaches each real browser profile on the machine
(`owner: user`), with the folder's created time and the last time the profile browsed; a listed
managed driver reaches its own window, on a profile of Flowpad's (`owner: flowpad`). The profile
part of an id is the profile's folder id, never its displayed name. A profile list this process may
not read (macOS privacy) is read off the folders, so those browsers are named by folder id.

A row has one state word:

| `state` | Meaning | Decided by |
|---|---|---|
| `setup_required` | something is missing; `needs` says what: `name`, `extension` or `app` | the person's name for it, then files on disk; nothing is started |
| `ready` | set up, at rest | — |
| `connected` | proof only | a window of Flowpad's that answers; for a browser of the person's own, the session's check of which profile it is in |
| `failing` | a session reported it (`error`), and nothing has proven it since | `flow browser error`, or a failed check |

A row also carries `action`, the one thing a person can do on it: `setup` (it needs a name or the
extension: the setup page does both and checks the round trip), `install` (only the browser app itself
is missing), `open`, or `show` for a connected browser (its window is up already; the button brings it forward).
`pickable` is `state != setup_required`. Whether a session's *worker* can use a browser is said on
the session (`reason`), not on a row.

**A browser of the person's own is set up by hand.** Flowpad cannot tell their profiles apart:
the browser's list of profile names is not readable everywhere (macOS refuses it), so a row would
say `Profile 1` and nobody could tell whose it is. Such a browser starts as `setup_required` with
`needs: name` (`browser_drivers.needs_name`). **Set up** in the menu opens its window
(`open_browser`, one command line per operating system) and asks, in Flowpad, what to call it; the
saved name is what maps it. Until then it cannot be selected or offered to a data source, and its
name cannot be cleared afterwards. What its driver needs (`extension`) shows only once it is named.
**The first browser a person names becomes the selected one.**

**A change shows in every open window at once.** Whatever writes one says `browsers.changed`
([flow-events](flow-events.md)), also from a script or a session's own tools, and the menu, the channel rows and
the session cards read the list again (`Project.onBrowsersChanged`). They also ask every 5 seconds, for what nothing
says: a window the person closed by hand, and the last browser call.

The footer's browser menu and `flow browser list` show that same list (`browsers` of the project's
`browser-status`), ordered with the selected browser first, then the ones set up, then by last
use. `browser-status` also answers `selected` and `session` (the `BrowserLaunch`: the browser, who
decided it, or why there is none). Python code reads the list through `flow_sdk.browsers`
(`list_browsers`, `get_browser`, `create_browser`, `rename_browser`, `delete_browser`, `hide_browser`,
`report_browser_error`, `open_browser`).

| Command | What it does |
|---|---|
| `flow browser create <name> [--app <app>]` | make a browser of Flowpad's own, with an empty profile |
| `flow browser rename <browser> <name>` | what it is called on this computer |
| `flow browser delete <browser> --yes` | delete one made with `create`, with its profile and sign-ins |
| `flow browser use <browser>` | select the browser this computer's sessions use |
| `flow browser select <browser\|none>` | the person's order for this session: its tab's page opens there now, its tools follow at its next launch |
| `flow browser setup [<browser>]` | open a browser on its setup page; with no id, the one used last that is not set up |
| `flow browser front [<address>]` | show the person a page (a sign-in) in this session's browser; no address: the session's own tab. The person's own browser needs the address; in Flowpad's own, a page already open on that site is shown instead of a second one |
| `flow browser verify` | print the page that tells which browser a tab is in, for this session |
| `flow browser error <browser> <message>` | report a failing browser: its row shows the message until the browser is selected again or proven |
| `flow browser window <start\|status\|front\|stop>` | the internal browser's window, its one entry point |

In the menu, clicking a row selects it on this computer; inside a session it is also that
session's own, from its next launch. A session whose browser is not the selected one says so in one
line, with "Use the selected browser". Each row has its one action and a "more" menu with Rename,
Hide and Reset setup. A name is kept per machine (`preferences.browser.names`) and never changes
the id. A hidden browser is kept per machine in `preferences.browser.hidden`, the menu shows it
only under **All** (where it can be shown again), and `flow browser list` leaves it out. Nothing is
uninstalled.

## Setting up a browser of the person's own, and checking it

Flowpad finds the person's profiles on disk but cannot tell, at run time, which one the extension
is driving. Set up opens the setup page (`GET /api/v1/browser-setup?browser=<id>&project=<id>`,
entered through the local gate) inside that profile. Serving it sets an HttpOnly cookie
`flowpad-browser-<port>` holding the browser's id, kept 400 days (the port is in the name because
cookies ignore the port). The page itself is a plain SDK page, `flow_sdk/server/pages/browser-setup.html`:
its Save is the SDK's `project.renameBrowser`, the project's `browser-name` action.

`GET /api/v1/browser-setup/whoami?process=<id>` reads the cookie back and **checks it against the
session's browser**: it answers `{browser_id, name, expected, match}` and records the result
itself. A match is kept on the session (`context_data["browser_verified"]`), which is what makes
the row `connected`; a tab in another profile, or in one never set up, is reported on the row
(`WRONG_PROFILE`). A session on the extension is told to open that page (`flow browser verify`
prints it) before its first browser action.

### Setup's round trip

The setup page proves the browser without a session (`flow_sdk/core/browser_check.py`): it steps
through **Name → Connect the browser → Verify**, and starts the check by itself once the browser is
named (`POST /api/v1/browser-setup/check {browser, worker}`; it polls `GET …/check?browser=&worker=`, a
`browser.check` value: `worker`, `connect`, `verify`, `found`, `error`, plus the row's `name`,
`state`, `via` and `workers`).

**A check is for one worker.** A browser can be reached by one worker and not by another, so the
page has a worker select beside **Check again**. `workers` lists the workers installed here that
the browser's driver supports; with none named, the first of them runs. A worker outside that list
is not asked.

The check has one headless turn of that worker, on its small model and given that browser, open
`whoami?check=<one-use token>`. Its session's own startup check (`whoami?process=`) answers the
check too. Before the turn:

* a window of Flowpad's (`managed`) is started when it is not running (`connect`);
* a browser of the person's own must hold the worker's extension in that profile (else
  `connect: missing`, and the page links to its store entry).

Every result is kept per machine and per worker (`preferences.browser.checks
{<browser>: {<worker>: {ok, at, error}}}`) and comes with the browser as `checks`: the footer menu's
row and `flow browser list` show each worker with ✓ or ✕.

* A match is the browser's proof (`preferences.browser.verified {<browser>: at}`): it clears the
  row's error and selects the browser when none is selected; the row is `connected`.
* Any failed end is reported on the row, which turns `failing`: a page that opened elsewhere
  (`WRONG_PROFILE`), or a worker whose turn ended with no page opened (`<worker>: <reason>`).

## Settings are this machine's

A driver's config lives in the instance's `preferences.json` (`preferences.browser.config.<name>`),
next to the selected browser (`preferences.browser.selected`). A profile is a folder of Flowpad's
own under `~/.flow/instances/<instance>/browser/`; a real user profile is never used by a managed
driver. Each browser of Flowpad's own has a folder there with its profile, its window's `state.json`, start lock
and log:

| Folder | Browser |
|---|---|
| `browser/` | the internal one |
| `browser/drivers/<driver>/` | the one another driver comes with |
| `browser/drivers/<driver>/browsers/<name>/` | one that was made; `browser.json` holds its name, app and date |

`flow_sdk/core/own_browsers.py` says where a browser lives, and makes and deletes one;
`flow_sdk/core/agent_browser.py` is the one writer of a window's state.

## Adding a browser

Add a folder with the three parts above. `tests/unit/test_session_browser.py`
(`test_a_browser_is_a_folder`) proves a driver no code names is listed, attached with its own
server and limited to the workers it declares.

```statements
tag: browser_drivers.kind
statements:
  - text: A browser's id is <browser app>:<profile folder id>; the driver that reaches it is not part of the id.
    basis: stated
    about:
      - flow_sdk/schema/data_spec/browser_driver_spec.py
      - flow_sdk/core/browser_drivers.py
  - text: A browser has a name and a profile; the id is with the profile's folder id; the name is initialized to the profile name, but the user may edit the name inline.
    basis: stated
    about:
      - ui/src/components/footer/BrowserChip.tsx
      - flow_sdk/core/browser_drivers.py
  - text: A browser profile of the person's own starts as setup required; Set up opens it and asks its name; the saved name maps it, and a browser that is not set up cannot be selected.
    basis: stated
    about:
      - flow_sdk/core/browser_drivers.py
      - ui/src/components/footer/BrowserChip.tsx
  - text: A browser has one state, setup_required, ready, connected or failing; connected only comes from proof.
    basis: stated
    about:
      - flow_sdk/schema/data_spec/browser_driver_spec.py
  - text: The internal Flowpad browser is in no list and cannot be selected by the user; it is used only when it is named explicitly.
    basis: stated
    about:
      - flow_sdk/core/browser_drivers.py
      - flow_sdk/system_projects/flowpad_assistant/agentic-assets/browser_driver/agent/browser_driver.json
  - text: A browser of Flowpad's own is created through the SDK, together with its profile; Flowpad can have several, each with its own profile and window.
    basis: proposed
    about:
      - flow_sdk/browsers.py
      - flow_sdk/core/own_browsers.py
```

```statements
tag: browser_drivers.choice
depends_on:
  - browser_drivers.kind
statements:
  - text: A session uses the browser selected on this computer unless the user orders otherwise; one browser is selected per computer.
    basis: stated
    about:
      - flow_sdk/builtin/agentic_process/browser_choice.py
  - text: The session defines the browser it uses, and it is set upon launch; the launch context may set it, and a message channel or data source may enforce its own browser.
    basis: stated
    about:
      - flow_sdk/builtin/agentic_process/browser_choice.py
      - flow_sdk/builtin/agentic_process/process_assets.py
      - flow_sdk/system_projects/flowpad_assistant/agentic-assets/data_driver/agent/transport.py
  - text: A user request always takes priority over the launch context and the selected browser.
    basis: stated
    about:
      - flow_sdk/builtin/agentic_process/browser_choice.py
  - text: There is no fallback to the internal browser or to any other browser; a session whose browser cannot be used has none and is told why.
    basis: stated
    about:
      - flow_sdk/builtin/agentic_process/browser_choice.py
      - flow_sdk/builtin/agentic_process/system_prompt.py
  - text: A channel read through a page offers the user's browsers only.
    basis: stated
    about:
      - flow_sdk/system_projects/flowpad_assistant/agentic-assets/data_driver/agent/source.py
```

```statements
tag: browser_drivers.menu
depends_on:
  - browser_drivers.kind
statements:
  - text: Clicking the browser icon in the footer shows this machine's browsers, one row per profile.
    basis: stated
    about:
      - ui/src/components/footer/BrowserChip.tsx
      - flow_sdk/builtin/project.py
  - text: The scan lists the machine's real browser profiles, with name, created time and last-used time.
    basis: stated
    about:
      - flow_sdk/core/browser_profiles.py
  - text: Chrome debug stays in the list.
    basis: stated
    about:
      - flow_sdk/system_projects/flowpad_assistant/agentic-assets/browser_driver/chrome_debug/browser_driver.json
  - text: The session checks at first use which profile it is really in; a mismatch is reported on the browser's row.
    basis: stated
    about:
      - flow_sdk/server/routes/browser_profiles.py
      - flow_sdk/system_projects/flowpad_assistant/agentic-assets/browser_driver/extension/instructions.md
  - text: A change to this computer's browsers shows in every open Flowpad window in real time.
    basis: proposed
    about:
      - flow_sdk/core/browser_drivers.py
      - ui/src/components/footer/BrowserChip.tsx
```

```statements
tag: browser_drivers.cli
depends_on:
  - browser_drivers.menu
  - browser_drivers.choice
statements:
  - text: The agent communicates with the browser status using a CLI, flow browser list, show, select and use; this is the same list the user sees.
    basis: stated
    about:
      - flow_sdk/cli/commands/browser_cmd.py
      - flow_sdk/builtin/project.py
  - text: The session's system prompt names the selected browser and carries the rules for using the browser CLI.
    basis: stated
    about:
      - flow_sdk/builtin/agentic_process/system_prompt.py
      - flow_sdk/system_projects/flowpad_assistant/instructions/browser.md
  - text: If the session's browser, given by flow browser show, is failing, the agent stops, updates the list with the error and asks for guidance.
    basis: stated
    about:
      - flow_sdk/system_projects/flowpad_assistant/instructions/browser.md
      - flow_sdk/cli/commands/browser_cmd.py
  - text: The list error state is reported by flow browser error <browser> <error message>.
    basis: stated
    about:
      - flow_sdk/cli/commands/browser_cmd.py
      - flow_sdk/core/browser_drivers.py
  - text: Select changes the current session; use selects the browser of this computer.
    basis: stated
    about:
      - flow_sdk/cli/commands/browser_cmd.py
      - flow_sdk/builtin/project.py
  - text: An error on a row clears when that browser is selected again or proven again.
    basis: stated
    about:
      - flow_sdk/builtin/project.py
      - flow_sdk/core/browser_drivers.py
  - text: The internal window has one entry point, flow browser window, which the real-browser skill uses.
    basis: stated
    about:
      - flow_sdk/core/agent_browser.py
      - flow_sdk/system_projects/flowpad_assistant/.claude/skills/real-browser/scripts/browser.mjs
  - text: flow browser create and flow browser delete do what the SDK does.
    basis: proposed
    about:
      - flow_sdk/cli/commands/browser_cmd.py
      - flow_sdk/builtin/project.py
```
