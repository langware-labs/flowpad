---
id: a6481919-df9f-4cbb-a089-73fc45f6be5d
tags:
- browser_drivers.kind
- browser_drivers.choice
- browser_drivers.menu
- browser_drivers.cli
---
# Browser drivers

A **browser driver** is one way a session drives a browser. It is a folder,
`agentic-assets/browser_driver/<name>/`, shipped with Flowpad:

| File | What it is |
|---|---|
| `browser_driver.json` | the manifest (`BrowserDriverSpec`, `flow_sdk/schema/data_spec/browser_driver_spec.py`) |
| `instructions.md` | what a session using it is told — the `BROWSER` layer of its system prompt |
| `agentic-assets/webapp/editor/` | its editor (three files; the behaviour is the SDK's `mountBrowserEditor`) |

Nothing outside the folder names a driver. The loader (`flow_sdk/core/browser_drivers.py`) reads
the folders; the launch, the footer menu and the editor ask the manifest.

## Shipped drivers

| Name | Title | Workers | How it reaches a session | Window |
|---|---|---|---|---|
| `agent` | Flowpad integrated browser | all | MCP server `agent_browser` | Flowpad's own, a free port |
| `chrome_debug` | Chrome debug | all | MCP server `chrome_debug` | Chrome Canary on port 9222; one already running there is reused |
| `extension` | Chrome extension | claude | the worker's own `--chrome` switch | the user's Chrome |

## The manifest

| Field | Meaning |
|---|---|
| `workers` | the supported workers by vendor key (`claude`, `codex`, `copilot`, `opencode`, `deepagents`); `*` is every other worker. Each entry: `attach` (`mcp_server` or `harness_extension`) and `setup` (what a person does first, for that worker). A worker with no entry is unsupported. |
| `mcp` | the server a session gets: `name`, `command`, `args`. Never name it `browser`: Copilot's model API reserves that namespace and refuses the whole turn. Templates over the config plus `{python}` and `{driver}`; a value fills one argument. |
| `managed` | Flowpad starts and owns the window, on a profile of its own (`flow_sdk/core/agent_browser.py`). |
| `apps` | the browser apps a managed driver may run (`chrome`, `edge`, `brave`, `chromium`, `canary`). |
| `probe` | how availability is read without starting anything: `cdp` or `extension`. |
| `config_fields`, `defaults` | what a person can set: `app`, `profile`, `port`. |
| `tool_prefixes` | the tool names that mean "this session drove this browser". |

## Which driver a session gets

`browser_choice.decide`, most specific first: the session's own browser, the project default on
this computer, the project's recommendation, then `agent`. A choice is a driver's name or a browser
kind (below); `browser_drivers.driver_of` reads the driver off either. A driver that does not
support the session's worker is replaced by `agent`, and the answer keeps what was asked
(`requested`) so the menu can say why.

The session's own browser is `context_data["browser"]`: what its launch asked for, what
`flow browser select` set, or what its first launch decided — the launch keeps that decision
(`keep_choice`), so a later change of the project default never moves a session to another browser.

## A channel read through a browser

A message channel read in a signed-in page (LinkedIn, WhatsApp Web, Telegram Web) is a connector of the `agent` data driver
(`agentic-assets/data_driver/agent/`, `CONNECTOR_PROFILES` row with `browser=True`). To a person it is
a channel like any other: the driver offers it as a tile of its own in "Add a channel" (`offers` in its
manifest), whose form asks for the browser alone. The source's
config names its browser (`browser`: a browser's id, picked in the form from this machine's list, or
a driver's name); the worker's launch asks for it as the session's own (`context_data["browser"]`),
so the project default never replaces it.

- The source refuses to run on another browser (`require_browser`, `wrong_browser`): a worker the
  driver does not support would read another account's inbox.
- A page shows no message id and a time to the minute, so `page_batch.py` (run by the worker)
  builds each record's id from the conversation, sender, minute and words, and turns the page's
  local time into UTC. The reader and the sender both use it, so a sent message and its later
  read are one record. An edited message is a new one; a deleted one stays.
- The worker reports `no_browser` or `signed_out` when a person must act; both park the source.
- A connector whose profile names no send persona is read only (WhatsApp Web): a send is refused
  before a worker is spent. Its reader opens one-to-one chats only, keys each by the contact's phone
  number in digits (the API WhatsApp driver's key), and a chat it opens becomes read on WhatsApp.
- Telegram Web reads and sends one-to-one chats. Each chat is keyed by the peer id its chat-list row
  links to (`#<id>`: the Bot API `chat_id`, the `telegram` driver's key), so groups (negative ids)
  are skipped unopened, and Telegram's own service chat (`777000`, login codes) is never opened.

## Browsers, transports and their states

A **browser** is one browser a session can be given: a browser app and one profile of it, named
`<app>:<profile>` (`chrome:Profile 2`). The profile part is the profile's folder id, never its
displayed name. How a browser is reached is not in its name: each browser has **transports**
(`extension`, `cdp`), one per driver that reaches it, the best first. Two drivers that reach the
same profile give one browser with two transports.

`browser_drivers.list_browsers` builds the list (`BrowserSpec`): a managed driver reaches its own
window, on a profile of Flowpad's (`owner: flowpad`); the driver that rides the worker's extension
reaches each real browser profile on the machine (`owner: user`), with the folder's created time and
the last time the profile browsed. A profile list this process may not read (macOS privacy) is read
off the folders, so those browsers are named by folder id.

A transport (`BrowserTransportSpec`) keeps what is set up apart from what is live:

| Field | Values | Decided by |
|---|---|---|
| `setup` | `ready`, `needs_setup` (`needs`: `name`, `app` or `extension`) | the person's name for it, then files on disk; nothing is started |
| `connection` | `live`, `idle`, `failed` (`error`: what a session reported) | proof only: a window that answers, or a session's own call |
| `scope` | `profile`, `browser` | `browser` when several profiles could be the connected one |
| `supported` | true / false | whether the session's worker can use the driver |
| `status` | `unsupported`, `needs_setup`, `failed`, `live`, `idle` | one word derived from the four above, for a menu |

**A browser of the person's own is set up by hand.** Flowpad cannot tell their profiles apart:
the browser's list of profile names is not readable everywhere (macOS refuses it), so a row would
say `Profile 1` and nobody could tell whose it is. Such a browser starts as `needs_setup` with
`needs: name` (`browser_drivers.needs_name`). **Set up** in the menu opens its window
(`open_browser`, one command line per operating system) and asks, in Flowpad, what to call it; the
saved name is what maps it. Until then it cannot be selected, picked as a default, or offered to a
data source, and its name cannot be cleared afterwards. What its driver needs (`extension`) shows
only once it is named. Flowpad's own windows are never asked.

A session being set to use a browser never makes it `live`. The worker's extension says only that
a browser is connected, not which profile, so with the extension in several profiles its connection
has scope `browser`: the menu says it once above the rows, and no row turns green.

The footer's browser menu and `flow browser list` show that same list (`browsers` of the project's
`browser-status`); `flow browser show` prints the browser the calling session has. Python code reads
it through `flow_sdk.browsers` (`list_browsers`, `get_browser`, `rename_browser`, `hide_browser`,
`report_browser_error`, `open_browser`).

| Command | What it does |
|---|---|
| `flow browser select <browser>` | this session's own browser; it applies at its next launch |
| `flow browser default <browser>` | the project default on this computer |
| `flow browser error <browser> <message>` | reports a failing browser: its row shows the message until the browser is selected again or the session's next call on it succeeds |

In the menu, picking a row inside a session selects for that session; elsewhere it sets the project
default. Each row has one action — Set up, then Install, then Open, by what is missing — and a
"more" menu with Rename and Hide. A name is kept per machine (`preferences.browser.names`) and never changes the id.
A hidden browser is kept per machine in `preferences.browser.hidden`, the menu shows it only under
**All** (where it can be shown again), and `flow browser list` leaves it out. Nothing is
uninstalled. The rules an agent follows are in the shipped `instructions/common.md`.

A choice saved before browsers had ids of their own (`chrome.extension.name.Profile 2`) names the
same browser: `browser_id_of` reads it wherever one was stored (the saved names, errors and hidden
marks, a project's pick, a session's own browser, a data source's `browser`), and what is written
from then on is the new id.

Selecting a browser records the profile; nothing yet makes the worker's extension attach to that
profile rather than another connected one.

## Setting up a browser of the person's own

Flowpad finds the person's profiles on disk but cannot tell, at run time, which one the extension
is driving. Set up opens the setup page (`GET /api/v1/browser-setup?browser=<id>&project=<id>`,
entered through the local gate) inside that profile. Serving it sets an HttpOnly cookie
`flowpad-browser-<port>` holding the browser's id, kept 400 days (the port is in the name because
cookies ignore the port). The page itself is a plain SDK page, `flow_sdk/server/pages/browser-setup.html`:
its Save is the SDK's `project.renameBrowser`, the project's `browser-name` action.

`GET /api/v1/browser-setup/whoami` reads it back: `{browser_id, name}`, or `browser_id: null` when
the profile was never set up here or the cookie was cleared. `flow browser verify` prints this
session's browser and that page's url; the agent opens it in its own tab and compares.

## Settings are this machine's

A driver's config lives in the instance's `preferences.json` (`preferences.browser.config.<name>`),
next to the pick (`preferences.browser.pick`). A profile is a folder of Flowpad's own under
`~/.flow/instances/<instance>/browser/`; a real user profile is never used by a managed driver.
The row's actions are what the editor calls: `describe`, `config`, `window` (`open` / `close`).

## Adding a browser

Add a folder with the three parts above. `tests/unit/test_session_browser.py`
(`test_a_browser_is_a_folder`) proves a driver no code names is listed, picked, attached with its own
server and limited to the workers it declares.

```statements
tag: browser_drivers.kind
statements:
  - text: A browser's id is <browser app>:<profile folder id>; how it is reached (its transports) is not part of the id.
    basis: stated
    about:
      - flow_sdk/schema/data_spec/browser_driver_spec.py
      - flow_sdk/core/browser_drivers.py
  - text: A browser has a name and a profile; the id is with the profile's folder id; the name is initialized to the profile name, but the user may edit the name inline.
    basis: stated
    about:
      - ui/src/components/footer/BrowserChip.tsx
      - flow_sdk/core/browser_drivers.py
  - text: A browser profile of the person's own starts as setup required; Set up opens it and a popup in Flowpad asks its name; the saved name maps it, and a browser that is not set up cannot be selected.
    basis: stated
    about:
      - flow_sdk/core/browser_drivers.py
      - ui/src/components/footer/BrowserChip.tsx
  - text: Transport kinds are extension and cdp; each transport has its own setup state (ready, needs_setup) and connection state (live, idle, failed), and live only comes from proof.
    basis: stated
    about:
      - flow_sdk/schema/data_spec/browser_driver_spec.py
  - text: The profile part of an id is the profile's folder id (Default, Profile 2), not the name the browser displays; the displayed name, when readable, is what the editable name starts as.
    basis: stated
    about:
      - flow_sdk/schema/data_spec/browser_driver_spec.py
```

```statements
tag: browser_drivers.choice
depends_on:
  - browser_drivers.kind
statements:
  - text: A process stores the default browser driver in its private context once asked.
    basis: stated
    about:
      - flow_sdk/builtin/agentic_process/browser_choice.py
      - flow_sdk/builtin/agentic_process/process_assets.py
  - text: A message channel or data source may override the process browser.
    basis: stated
    about:
      - flow_sdk/builtin/agentic_process/browser_choice.py
      - flow_sdk/system_projects/flowpad_assistant/agentic-assets/data_driver/agent/transport.py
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
  - text: The extension is assumed to be per profile for now.
    basis: stated
```

```statements
tag: browser_drivers.cli
depends_on:
  - browser_drivers.menu
  - browser_drivers.choice
statements:
  - text: The agent communicates with the browser status using a new CLI, flow browser list, show and select; this is the same list the user sees.
    basis: stated
    about:
      - flow_sdk/cli/commands/browser_cmd.py
      - flow_sdk/builtin/project.py
  - text: Instructions in the common agent set the rules for setting the browser; the CLI helps further.
    basis: stated
    about:
      - flow_sdk/system_projects/flowpad_assistant/instructions/common.md
  - text: If the selected browser, given by flow browser show, is failing, the agent stops, updates the list with the error and asks for guidance.
    basis: stated
    about:
      - flow_sdk/system_projects/flowpad_assistant/instructions/common.md
      - flow_sdk/cli/commands/browser_cmd.py
  - text: The list error state is reported by flow browser error <browser> <error message>.
    basis: stated
    about:
      - flow_sdk/cli/commands/browser_cmd.py
      - flow_sdk/core/browser_drivers.py
  - text: Select changes the current process; default sets the project default.
    basis: stated
    about:
      - flow_sdk/cli/commands/browser_cmd.py
      - flow_sdk/builtin/project.py
  - text: An error on a row clears when that browser is selected again or its next call succeeds.
    basis: stated
    about:
      - flow_sdk/builtin/project.py
      - flow_sdk/core/browser_drivers.py
```
