---
id: 098a70ff-0160-4950-aa04-b7e7d1990ea2
name: mockify
description: 'Turns a product idea into a clickable HTML mock of the user journey
  that the user can walk and comment on — every screen in order, a journey bar
  and a per-screen feedback box (text + image) whose comments come back to this
  session in one Execute. Two modes: real, the default (built from a running app''s
  captured DOM and CSS, so it looks exactly like the app), and fast (HTML in the
  product''s tokens — only for a product that does not run here, or a sketch on
  request). Use for "mock this flow", "show me the UX", "make a clickable mock" or a
  design discussion needing screens before code; also when mock feedback arrives or a mock is approved.
  `mockify plan` / `mockify implement`: build the approved mock, each item proven against its screen.
  `mockify test`: a regression test on the current UI (manual_regression .md). `mockify guide`: a
  click-through guide of the app as it is ("send them the steps"), as one file. NOT for a working
  app (web-app-builder), a one-page report or chart (html-builder), or slides (decker).'
---

# mockify — a clickable journey the user can give feedback on

A mock exists to get a decision. It shows the journey screen by screen, in the product's own look, with
the details being discussed written ON the screens; the reviewer walks it, leaves comments per screen,
and submits them back to you. It is not the product: no backend of its own, no real data.

**A mock never lives in the repo.** Every mock, its kinds, its datasets and its feedback live in the
**mock project** — `$TMPDIR/mockify/<repo folder name>/`, a Flowpad project of its own outside the repo. It is marked `scratch`, so it stays out of the user's project list.
Nothing is written into the repo until the person presses **💾 Save to repo** (the journey bar's popup toolbar) (or asks for it in
words) — then "Save to repo" below copies that one mock in. Never `install_data.py`, `DM ds-put` or a mock folder into the repo.

**A mock is data.** Its screens and its walk are a `mockify.mock` row in the mock project's `mocks` dataset; every comment
is a `mockify.feedback` row in `mock-feedback` (text, optional image, optional decision id, status); once it
is approved, everything it owes the product is a `mockify.build_item` row in `mock-build`.
The page reads and writes those rows through the Flowpad SDK. Every data step follows the
**data-management** skill — load it, and obey its ground rules (probe first, rows only through
`dm_ctl` / the SDK, never by hand). `DM` below is its `dm_ctl` shell function.

## Setup — the mock project (once per repo, again whenever the skill's kinds change)

```bash
"$FLOWPAD_PYTHON" <this skill>/scripts/mock_project.py ensure <repo root>
# {"root": "<mock project>", "project_id", "ns", "mocks": "<…/dataset/mocks>", "feedback": "<…/dataset/mock-feedback>", "build": "<…/dataset/mock-build>", "webapps": "<…/webapp>"}
```

It makes (or finds) `$TMPDIR/mockify/<repo folder name>/`, registers it as a project, installs the kinds
(`schema/`, in the mock project's own namespace `mocks_<repo ns>` — never the repo's, or a restart drops them) and the `mocks` / `mock-feedback` / `mock-build` datasets, applies and indexes them.
Repeat it any time: it finds the same project. `<mock project>` below is its `root`. First time on this
Flowpad: prove the kinds in a data-management probe (good value fits, a broken one is refused).

## From idea to built product — the stages, in order, none skipped

| stage | command | output | done when |
|---|---|---|---|
| **Design** — the three phases below | `mockify` | the mock, walked and commented on | the person approves it |
| **Approve** | the bar's **✓ Approve**, or the person's words | the mock row is `approved`; its **build list** is rows in `mock-build` | the person has the list |
| **Plan** | `mockify plan` | every list item has `where` (the code that carries it), or is a flag | no item without one |
| **Implement** | `mockify implement` | every item built, then proven beside its mock screen | `build_list.py report` exits 0 |

Design, the mock's own three phases:

| phase | output | done when |
|---|---|---|
| **1. Tree** | the mock row's **screens** and **tree** — `tree.py validate` says OK | the user has the tree (`tree.py show`) |
| **2. Screens** | ONE `index.html` holding every screen as its own `<section data-screen>` | `build_mock.py` wrote it with no missing screen |
| **3. Validate** | `validate_mock.py` PASS, then your own look at every screen | PASS + screenshots looked at |

The failure this order prevents: a mock that is one base screen with small patches, where clicking a
control changes nothing. Every screen is planned, then built in full, then checked against its plan.

**Questions end with planning; a build is whole.** Every open question — a decision on a screen, a flag, an
approval you would want, a branch or a permission you need — is asked and answered before the build starts.
Once the build starts (an approved plan, `mockify implement`, or the person saying "go") you build ALL of it in
one run: no partial build, no stopping between steps to ask or to wait for a review, no "say go for the next
part". Never write such a stop into a plan. Stop mid-build only for a real blocker (something that cannot be
built at all, or an action that needs the person's confirmation), say it in the first line, and keep building
everything that does not depend on it.

After approval the mock is a **contract**: "Approve", "`mockify plan`" and "`mockify implement`" below are how it is kept.

## Phase 1 — Tree: write the screens and the walk

A mock is two lists on its row. **`screens`**: every screen, once, with its buttons. **`tree`**: the walk, a flat list
of nodes, each showing one screen with one button highlighted. A screen the journey comes back to is shown by
another node with another button lit; it is never drawn twice.

**Screen** (`mockify.screen`):

| field | what |
|---|---|
| `id`, `app`, `title`, `note` | the screen, the product it lives in, the detail to react to |
| `scenario` | what the user sees and does here, in a sentence or two — the brief the screen is built from |
| `source` | `capture` (a live-app state you will reach and capture) or `built: <why>` (the live app cannot reach it) |
| `persona`, `device` | whose screen it is (an id from the row's `personas`) and what it is on; absent = the row's `persona` / `device` |
| `tag` | `existing` (default: the product today, its changes drawn as a diff) or `new` (only the suggestion has it; no marks). **The tag never decides whether a screen is walked** |
| `buttons` | every clickable thing the reviewer will try: `{id, label, does?, opens?}`. `opens` is the screen it leads to; without it the button is there but not part of this mock |
| `state` | optional assertion, `["ticket=picked"]`: what must be true wherever this screen is shown |
| `changes`, `decisions` | the proposed changes ON this screen (see "Existing vs new"); open questions, each `{id: "D1", question: "…"}` (ids unique across the mock) |

**Node** (`mockify.node`): `{id, screen, highlight?, parent?, when?, set?}`

- **The order of the list is the walk.** Next goes to the next node, Back to the previous one, Restart to the first.
- **`highlight`** is the button that glows: the way to the next node, so it `opens` that node's screen. Leave it out
  only when nothing on the screen leads on (a wait, the end of a side path); then the bar's Next glows.
- **`parent`** puts a node on a side path of another node, right after it: what a menu, a cancel or an "About" opens.
  A side path may have side paths of its own. `when` says when it happens ("if denied").
- **`set: ["desk=on"]`** says what pressing the button changes. It holds from the next node to the end of that path; a
  side path changes nothing for what comes after it. The row's `vars` declare them: `{name, values, initial}`.
- **Numbers** are computed from the order and `parent`, never written: 1, 2, 3 on the main path; 2.1, 2.2 on the
  side path of 2; 2.1.1 on the side path of 2.1.

**Nothing moves without a click or a key.** No timer, no screen that opens by itself, no "show it for a moment, then go
on". To show where a click happens, add a node for that screen with that button highlighted.

A click on a button that does not glow goes where it leads: to the node after the one that highlights it, or, when no node does
(a "back" link), to the first node that shows the screen it opens.

```bash
DM ds-put <mock project>/agentic-assets/dataset/mocks <slug> '{"input": {"title": "…", "mode": "real",
  "status": "draft", "session": "<this process id>", "folder": "<webapp folder>", "repo": "<repo root>",
  "vars": [{"name": "channel", "values": ["none", "added"], "initial": "none"}],
  "screens": [
    {"id": "home", "app": "Flowpad", "title": "Home", "source": "capture",
     "scenario": "The user lands on Home and opens the + menu to add a channel.",
     "buttons": [{"id": "add", "label": "+ Add", "does": "opens the channel picker", "opens": "pick"},
                 {"id": "settings", "label": "Settings"}]},
    {"id": "pick", "app": "Flowpad", "title": "Pick a channel", "tag": "new", "source": "built: no picker today", "scenario": "…",
     "buttons": [{"id": "cancel", "label": "Cancel", "opens": "denied"}, {"id": "ok", "label": "Connect", "opens": "done"}]},
    {"id": "denied", "app": "Flowpad", "title": "Denied", "scenario": "…", "source": "capture",
     "buttons": [{"id": "again", "label": "Try again", "opens": "pick"}]},
    {"id": "done", "app": "Flowpad", "title": "Connected", "scenario": "…", "source": "capture", "state": ["channel=added"]}],
  "tree": [
    {"id": "home-add", "screen": "home", "highlight": "add"},
    {"id": "pick-cancel", "screen": "pick", "highlight": "cancel"},
    {"id": "denied-1", "screen": "denied", "parent": "pick-cancel", "when": "if denied", "highlight": "again"},
    {"id": "pick-ok", "screen": "pick", "highlight": "ok", "set": ["channel=added"]},
    {"id": "done-1", "screen": "done"}]}}'
python3 -I <skill>/scripts/tree.py validate <row.json>   # every broken link, by name — fix until it prints OK
python3 -I <skill>/scripts/tree.py show <row.json>       # the walk, numbered and indented: send THIS to the user
```

`tree.py validate` runs in milliseconds, with no browser: an unknown screen, button or parent, a highlight that does
not open the next node's screen, a side path not kept together, a screen no node shows, an undeclared var or value, a
`state` the way there does not produce. `build_mock.py` and `validate_mock.py` refuse a mock with problems.

- **Load the `product-taste` skill before writing the tree**, and plan each `new` or changed screen by it: why
  the person came, the one main action, what to leave out, which states exist. It judges only what the mock
  proposes: everything not under discussion stays as the product has it, and a gap elsewhere goes in the reply.
- **Start where the user really starts — and find it in the code first.** Before writing a screen, trace how the
  product does this action TODAY: the control that starts it, the dialog or page it opens, the components on
  the way (grep the UI for the action and the entity type). Plan the change as deltas ON that path, reusing its
  components. A new entry point, dialog or picker only when nothing exists — and say so in the reply. A mock that
  invents its own path beside an existing one gets thrown away.
- **Terse UI copy.** A menu, picker or popover row is a name plus a few words, on ONE line (`Agent browser · ready`). No subtitles, explanations or descriptions under it; a header is one word.
- **Real names, never placeholders.** Show a thing by its real name (a profile's own name, the account's email). "default" / "Default" reads as nothing to the reader: use it only to say the real name could not be found, and then say so ("Profile not found").
- **Shortest path, plain words.** A choice the product can default is a default, not a screen; a technical
  detail (keys, devices, protocols) goes in a tooltip or a settings/expert view, never in the main flow. One
  warning icon with its reason on hover beats a panel of explanations.
- A screen that looks different (a dialog open, a menu dropped, a toast shown) is its own screen, never a patch on
  another one. The same look with another button to press is NOT a new screen: it is another node.
- A page with several things to try is shown once per thing: its node, that thing's side path, then the page's next node.
- `session` is YOUR agentic process id — where Execute delivers the feedback. Read it from the env:
  `python3 -c 'import json,os;print(json.loads(os.environ["FLOWPAD_EXECUTION_SCOPE"])[0]["id"])'`.
  Never infer it from a file path (an attached screenshot lives under ANOTHER process's records), and
  never from `flow context` (that reads the browser tab, not the process).
- `DM ds-check` the row against the mocks dataset before the put; a refused put writes nothing.

Send the user the tree — `tree.py show`'s output (number · title → the button to press · persona · tag · state).

**Then go straight on to Phase 2 — do not stop to ask.** The walk is a status line, not a
checkpoint: open decisions go ON the screens (`data-decision`), where the reviewer answers them while
walking the mock. Stop before building ONLY for a real blocker: the app cannot run here, a screen's state
cannot be reached (and fast mode was not asked for), or the request is too unclear to plan a single
screen. "The user may want to change the plan" is not a blocker — they change it through feedback.

### The mode is real — fast only when the person says so

| mode | when | fidelity |
|---|---|---|
| **real** (always, for an app that runs here) | any screen of an app whose code is here — new, redesigned or existing | identical |
| **fast** | ONLY (a) the person asked for a rough sketch in their own words, or (b) the product does not run here at all (a third-party site) | recognisable |

**You do not get to pick fast.** Effort is never a reason ("the state is hard to reach", "it needs
seed data"). Reach the state (`reference/real-capture.md` §2 has recipes for the hard ones). If you truly
cannot, STOP and ask. A fast mock's row MUST carry `fast_reason` (the person's quoted words, or the product
that does not run here); the bar refuses a fast mock without it.

## Phase 2 — Screens: build every screen, into one HTML file

**Keep everything that is not under discussion.** Every screen is a full-window capture — top bar, rail,
tab rows, status bar. A control missing from a mock reads as "remove it".

- **real** (`reference/real-capture.md`): run the app yourself in its own dev / UI-only mode (never the
  person's running app or a copy of its data), drive it to each screen's state, capture `capture/<screen id>.html`.
  A `built` screen starts from the nearest capture, cloning real elements and the app's own classes
  (`scripts/check_classes.py`). `scripts/build_mock.py` assembles ONE `index.html` (a section per screen, CSS and
  icons inlined, app scripts stripped, the journey bar last); a screen with no capture stops it. Then
  `scripts/slim_mock.py index.html` drops unused CSS and inlines each repeated file once (~3× smaller).
- **fast** (with `fast_reason`): copy `templates/fast-mock/` to `<mock project>/agentic-assets/webapp/mock-<slug>/`,
  fill `webapp.json`, set `MOCKIFY.key` / `MOCKIFY.project` / `MOCKIFY.tree` (the output of `tree.py compile <row.json>`), paste
  `assets/mock-tree.js`, the flow-js skill's `assets/session-link.js` and then `assets/journey-bar.js`, and write one full `<section data-screen="<id>">` per screen; all but the first node's screen start `hidden`.

On every screen, both modes:
- **Every button with `opens` gets `data-button="<button id>"`** on its control (and nothing else carries one that is not
  a button of the screen) — a click moves the walk; the bar lights the one the node highlights. Any other control is inert, and the bar says "Not part of this mock" when it
  is clicked (mark one `data-dead` to also dim it). Never leave a control that silently does nothing.
- Real copy, not lorem: exact labels, the sentence that explains what is missing, the error text. Every
  state the discussion named (empty, waiting, failed, done, "finish later").
- Open decisions: `data-decision="D2"` on the element (the id from the row).
- No invented scope: a gap you noticed goes in the reply, not on a screen.
- The journey bar (`assets/journey-bar.js`, contract `assets/journey-bar.md`) is pasted inline as the last
  script — `build_mock.py` does it in real mode. Its 🎯 picker lets the reviewer comment on one element.

## Device / screen

A journey that leaves the desktop — a reply on a phone, an email opened on mobile — says so per screen:
`device: desktop | iphone | android` (the mock row's `device` is the default; absent = desktop). A phone
screen is captured in a real mobile context (`reference/real-capture.md` §3) and `build_mock.py` shows it in a
device frame at its own width, 1:1, with its own media queries and safe areas, beside desktop screens at full
size. An email client or other third-party app is a `built` screen: our content, its chrome. Fast mode: the
`mk-device` frame in `templates/fast-mock/`.

## Persona — whose screen it is

Every screen is someone's screen on some device. Name the people once on the row —
`personas: [{id: "owner", name: "Noa", role: "runs the support center"}, {id: "customer", name: "Dana", role: "opens a ticket"}]`
— a short first name and a few-word role, nothing more. Each screen says `persona: "<id>"` (absent = the row's `persona`).
With two or more personas every screen names one (`build_mock.py` and the validator fail otherwise). The bar
shows `👤 Noa · runs the support center · 🖥` on every screen and flashes it when the person changes.
Real mode: one signed-in instance per persona (`scripts/instance_ctl.sh launch dev-1` …, different hub users),
each screen captured from its persona's instance. An agent persona's screens are the agent's own session.

## Existing vs new — a UI diff, like git diff for designers

**Every screen is tagged** `EXISTING` or `NEW` (the bar draws the tag on the screen and in its title):

- **EXISTING** (`tag` absent or `existing`): the product as it is today, captured live. Its proposed changes are
  drawn **over it as a diff** — by default (the bar's **Diff** view) today's element is outlined **red** and the suggested
  version sits right after it, outlined **green**; a removal is red and struck through, an addition only green. Each
  side carries a small circle in its colour with the change's number in git-diff notation (`−2` / `+2`); hovering it says the whole change
  (`Change 2 · 3 elements removed — <title>`). The bar also offers **Today** (the screen untouched) and
  **After** (the screen as it would ship) — both clean, no outlines or labels; only **Diff** is annotated. Both versions show at once, so the reviewer never has to click to compare.
- **NEW** (`tag: new`): a screen that exists only in the suggestion. Everything on it is new, so it carries
  **no annotation** — no `changes`, no `data-change`, no templates. Draw it as it would be.

**Every change is visible, with room around it.** The bar gives a changed block room above it for its label and
keeps labels off each other; you make sure the change has context: keep the neighbouring rows, the section header
and the surrounding layout on the screen, and never put two changes on one element. A change the reviewer must
scroll a dialog to reach is fine; one that runs off the screen sideways, or hides another, is not. The verdict lives
on the label: a click opens the card — ✓ **approved by default**, or ✕ rejected, plus a comment. The bar draws the
outlines, labels and tags; the builder never draws its own banners, boxes or arrows.

| change type (`type`) | how it reveals (`mode`) | how the screen carries it |
|---|---|---|
| wording, value, control, section reshaped, table/data | `place` | today element `data-change="c1"` + `<template data-change-after="c1">` holding the suggested element(s) right after it |
| removed | `place` | today element `data-change="c2"` + an EMPTY `<template data-change-after="c2">` — shown red, struck through |
| added, new entry point | `place` | an anchor `<span class="mk-anchor" data-change="c3"></span>` where it goes + its template |
| new screen, screen replaced, flow changed | `screen` | `to: "<screen id>"` — a NEW screen (`tag: new`) that the label's card opens; `data-change` on the element that would lead there (the button, the row, the link) — no template |
| states (several looks of one new thing) | `screen` | one suggested screen per state, or a template per state as separate changes |
| alternatives (open question) | `place` | `options: ["A · …", "B · …"]` — the reviewer picks one |
| behaviour with nothing visible | — | **not a change on a screen**: it goes on the summary screen (the validator refuses an anchor with an empty template) |

- **Mark what actually changes.** The red outline and label sit on the element itself. A `screen` change sits on the control that leads to the new page (the button, the link, the row) — never on
  a nearby label. When the new page is reached from something the change adds, put the `data-button` inside the
  revealed version and do not make a second change for the page.
- A suggested screen is never deeper than the product would be: a new dialog opens over the PAGE, not over another
  dialog the product would have closed first. Build it from the page's capture, not from the screen before it.
- **Keep a dialog's own scrolling.** Never stretch a dialog to show all of it (no `max-height:none` / `overflow:visible`
  on its body): the reviewer then cannot reach what is below the fold. The bar's "↓ N changes below" points at the rest.
  The validator fails a change that cannot be scrolled into view, and a dialog opened over another dialog.
- Keep `note` short: why, and where it comes from (spec section, who decided).
- A NEW screen is on the walk like any other. A screen that is an ALTERNATIVE to today's (a change with `mode: screen`)
  is a side path of its screen's node, and its change card opens it too.
- Verdicts and comments are feedback rows (`change`, `vote` yes|no, `choice` on `mockify.feedback`) — the same
  Execute sends them. No row = approved. Act on every rejected change and every comment.
- Build the template's content the same way as any capture: clone the real element and edit the clone.

## Speed — capture once, edit many

- **One app instance for the whole mock**: start it once, keep it, capture every screen and every round from it.
  Never launch two in parallel (they race for ports); stop it when the mock is done.
- **Captures are a cache.** Re-capture a screen only when its scenario or state changed. A label or copy edit —
  in a feedback round too — goes into `capture/<id>.html` (or `--states`), then rebuild: no app, no browser.
- **A slow live state** (an agent run, a long job) may come from a recorded or seeded state; the screen says
  `source: "capture (seeded)"` and the reply names what was seeded.
- **Validate incrementally**: `validate_mock.py --screens a,b` checks the changed screens and their nodes (whole-page checks still
  run). The full run is required before the first show.

## Phase 3 — Validate

1. **The validator** (headless, from disk):
   ```bash
   DM ds-rows <mocks dataset> --match '{"key": "<slug>"}' > <scratch>/row.json
   uv run --with playwright python -I <skill>/scripts/validate_mock.py <mock-dir>/index.html \
     --row <scratch>/row.json --shots <scratch>/shots
   # first time on a machine: uv run --with playwright python -m playwright install chromium
   ```
   It checks every screen against its plan and every node with real clicks — above all that no screen is **the same as
   another**, that exactly the planned button glows and leads on, and that nothing moves by itself (the full list is in
   the script's docstring). Fix and
   rebuild until it prints **PASS**. Never present a FAIL.
2. **Look at every screenshot** in `--shots` — one per node (`<number>-<node>.png`), the button to press glowing, AND the per-change crops (`<screen>-<change>.png`:
   each change in the Diff view with 120px of context; red and green both readable, the label on nothing) — the validator proves structure, not that it looks right. Check
   each against its `scenario`: what it names (the selected record, the open dialog, the filled state) is ON the
   screen. An empty pane, "not found" or an error captured where the scenario expects content is a blocker — reach
   the real state, or build that pane from its component and mark the screen `built` — never ship it as the screen.
   Then judge each proposed change by `product-taste`, and fix what fails before presenting.
3. **Serve it through Flowpad** so feedback saves:
   Put the mock row FIRST and check the put printed `"ok": true` (a refused put writes nothing) — then serve and show it.
   ```bash
   flow app serve "Mock — <title>"      # from the mock folder; endpoint URL = app_url
   DM ds-put <mocks dataset> <slug> '{"input": {…, "app_url": "<url>", "status": "in_review"}}'
   ```
   The app is at `/api/v1/graph/service_endpoint/<endpoint id>/service/<route>/` (`#<node id>` opens a
   node). The mock folder holds `webapp.json`, so it is served as a webapp ASSET: after a backend restart the
   display sets it up again instead of showing a dead end. A `DM` put refused with "names a kind nobody
   registered" means the backend restarted — run `mock_project.py ensure` again. Inside your session never pass `--process`: the CLI reads `FLOWPAD_EXECUTION_SCOPE` itself, and a wrong id puts the tab beside another session's tab. From outside your session pass `--process <id> --no-show`. In the browser (your own tab): walk
   the main path once, Restart once, save one comment with an image and delete it (`DM ds-rows`).
4. **Real mode: the side-by-side is required.** The first screen beside the live app, both screenshotted,
   the pair attached to your reply (`reference/real-capture.md` §6).

## Present

`flow show entity <shown.typeid>` (the typeid `flow app serve` printed), then reply with: the mode in the first line (and `fast_reason` if
fast), the validator's PASS line, the side-by-side pair, the walk (`tree.py show`), what is captured vs
built, the open decisions (D1…), and: "Walk it, use 🎯 or ☰ → 💬 Feedback to leave a comment or an image,
then **▶ Execute** sends me what you have so far (☰ → Review shows exactly what I receive)." Mention
anything the real app did along the way that looked wrong.

## Reading feedback (when a Send prompt arrives)

The prompt names the mock and its ref. Read the comments as rows:

```bash
DM ds-rows <mock project>/agentic-assets/dataset/mock-feedback \
  --match '{"input.mock": "<mock ref>", "input.status": "submitted"}'
```

Each row: `node` (the stop of the walk it was made on: its screen, with the button that was lit), `text`, `decision` (a D-id it answers), `screenshot` (an image — it is on disk as
`<row folder>/input/screenshot.<ext>`; open it), `created`, and — when the reviewer pointed at an element —
`anchor` (`selector` to find it in the screen's HTML, `label`, its `html`, its position) and `element_shot`
(`input/element_shot.png`: the element as it looked). Change THAT element; the selector is where to look.

**Every sentence of a comment lands on a screen.** A comment often carries more than its anchor: a rule
("an added channel with no messages does not show here"), a second state, a list to narrow. Split it into its
instructions and draw each one where it would be seen — on the screen it names, or on a NEW screen (on
a side path if need be) when no existing screen is in the state that shows it. The trap is answering a part in the reply
instead ("needs data the product doesn't have yet — shall I?"): the reviewer looks at the mock, not the
reply, so an instruction that is not on a screen reads as ignored. Hard to build in code is not a reason
to leave it off the mock — draw it (`source: built: <why>`) and name the gap in the reply. Before re-showing,
list each instruction next to the node and element that now shows it; one with no place is not done.

Then:

1. Answer per node and per decision, in the order of the walk — say what you will change and what
   you will not, and why.
2. Revise the screens and the mock row (`DM ds-put` the row with its new screens / tree / decisions; settled
   decisions leave the row, their answer goes into the screen).
3. Set each comment you acted on to `addressed` (`DM ds-put-many` with their versions); set the mock to
   `revised`, then `in_review` again once re-shown. A mock that was `approved` is no longer approved: remove
   `approved_at` and wait for the approval again — unless the revision carries out feedback or a plan the person
   already approved: then it stays approved and the build goes on.
4. Rebuild, validate again (Phase 3) and re-show.

## Approve — the mock becomes a contract, and its build list is made

An approved mock is not a recommendation. From the moment the person approves it, the mock is what gets built:
every screen, every path, every control, every sentence.

**What counts as approval**: the bar's **✓ Approve** (it sets the row to `approved` with `approved_at` and sends you
one line), or ANY approval from the person — their words ("approved", "build it", "go") or an approved plan
(ExitPlanMode accepted) that covers this mock. Never ask for a second approval: a mock you revised while
carrying out an approved plan is approved with it. Set the row yourself (`DM ds-put` the row with
`"status": "approved", "approved_at": "<now, ISO>"`) and go on to the build list and the build in the same run. The bar refuses to approve over a comment nobody
answered, and so does the script.

**Make the list — the first thing you do, before any plan or code:**

```bash
B=<mock project>/agentic-assets/dataset/mock-build
DM ds-rows <mocks dataset> --match '{"key": "<slug>"}' > <scratch>/row.json
DM ds-rows <…/mock-feedback> --match '{"input.mock": "<mock ref>"}' > <scratch>/feedback.json
DM ds-rows $B --match '{"input.mock": "<mock ref>"}' > <scratch>/items.json        # empty the first time
python3 -I <skill>/scripts/build_list.py make <scratch>/row.json --feedback <scratch>/feedback.json \
  --html <mock-dir>/index.html --existing <scratch>/items.json \
  | DM ds-sync $B - --match '{"input.mock": "<mock ref>"}'
DM ds-rows $B --match '{"input.mock": "<mock ref>"}' > <scratch>/items.json && python3 -I <skill>/scripts/build_list.py show <scratch>/items.json
```

One item per thing owed, screen by screen as the walk first reaches them (a screen shown by many nodes is owed once): the
screen itself, its state, each change (a rejected one is left out and named), each decision with its answer, each button
that opens something. `--html`
makes a screen's item follow its drawing: redraw the screen and that item starts again. A `REFUSED` line says
what is missing (not approved, a tree problem, an unanswered comment) — fix that, never work around it.

Reply with the list (`show`'s output) and say that `mockify plan` is next. The list is rows, not your memory:
after a break or in a new session, read `mock-build` again; never rebuild it from what you remember.

## `mockify plan` — where each item is built

No product code yet. For every item, in order:

1. Find where the product carries it today — the control, the component, the route (grep first; reuse before
   new). Write it on the item: `build_list.py set <items.json> <n> todo --where "<file or component>: <what changes>"
   | DM ds-put-many $B -`.
2. An item that cannot be built as drawn: first look for a way that KEEPS the screen (a new parameter, a
   different mechanism behind the same control). Only when there is none it is a **flag**, and a flag is a redrawn
   screen, not a sentence: `set <n> flagged --note "<why>"`; say it in the first line of your reply; redraw that
   screen in the mock (the same phases), which moves the mock back to `in_review`; re-show it and wait. After the
   new approval run `make` again — with `--existing`, the items that did not change keep their state.
3. A plan, a review finding, a technical limit or your own better idea never changes a screen. Only the person
   does, on the mock.

4. Ask now everything the build will need answered: every decision still open on a screen (`decisions`), every
   choice between two ways to build an item, which branch the work goes on, anything you would otherwise stop for
   later. One round of questions, here; an open decision the person leaves unanswered is built as drawn.

Done when no item is without `where`, none is `flagged`, and no question is open. Send the person the list with
its `where` column.
Whatever plan document you write is this list in its order; it adds nothing the list does not have.

## `mockify implement` — build one item, prove it, then the next

The build is whole: every item, in one run, with no stop to ask or to wait (see "Questions end with planning").
A question you find now means planning missed it: take the choice that keeps the screen as drawn, note it on the
item, and go on.

Loop until `report` exits 0. Re-read the rows (`DM ds-rows $B … > <scratch>/items.json`) before each script call.

1. `build_list.py next <items.json>` — the one item to work on. Not another one.
2. Build it. `set <n> built | DM ds-put-many $B -`.
3. Prove it in the running product (the dev instance — never the person's running app): reach the same state,
   screenshot it, and put it beside the mock screen. Same place in the product, same layout, same controls, same
   words. For a button: click it and land where the mock says. For a state: reached for real, not assumed.
   - the same → `set <n> matches --shot <png>`
   - not the same → `set <n> differs --note "<what>"`, fix it, prove it again. Never move on over a `differs`.
   - cannot be checked here → `set <n> not_checked --note "<why>"` — an honest answer; a row left out is not.
4. A screen's items are all `matches` / `not_checked` before the next screen starts; `set` refuses otherwise.

When `next` returns nothing: walk the built product once from the first node to the last, side paths too, then

```bash
python3 -I <skill>/scripts/build_list.py report <scratch>/items.json     # the table; exit 1 = NOT DONE, with the reasons
```

Your reply is that table (mock item · where in the product · `matches` / `differs: …` / `not checked: …`) with
the screenshot pairs. Say "done" only on exit 0, and name every `not checked` in the first lines. A passing test
suite does not replace the table: tests prove behaviour, not that it is the agreed design. Never report "done"
over a known difference.

## `mockify test` — define a regression test on the current UI

The same three phases, but the mock is a **test scenario of the app as it is today**: the person walks it,
agrees what each screen must show, and the approved mock becomes `ui/tests/manual_regression/<area>/<name>.md`.
The `.md.ts` is written afterwards the usual way (`ui/tests/manual_regression/run_test_instructions.md`) — not here.

- **Look for an existing scenario first** (`grep -ril "<words of the flow>" ui/tests/manual_regression`, skip
  `_results/`). One that covers the flow → show it and offer to extend it instead of a new file.
- **Current UI only.** Real mode, every screen `source: capture`; never fast, never `built`. When the request
  differs from the app today — a screen, control or state it does not have — do not draw it. Say so in the
  plan reply: "<X> is not in the app today, so a test cannot check it — build it first, or use plain mockify
  to design it." A bug is not a different UI: for a test that pins a bug, the screen shows the app as it is,
  `expect` says the correct outcome, and the reply says the test fails today.
- **Plan fields** (on top of Phase 1): the mock's `test_md` (repo-relative path) and `setup` (the state the test
  starts from); per screen `expect`, and `url` where the test navigates (always the first). Write each `expect` from the captured screen:
  exact label, `data-testid`, state — stable things, never LLM text, times or ids. A check no screen shows
  (no 401, no console error, still there after refresh) is an `expect` on the screen where it is checked.
  Phase 3's validator fails a test mock with a drawn screen, no first `url` or no `expect`.
- **Side paths become tests**: the main path is test 1; each side path (with its `when`) is another test.
- **When the person approves** (in words, or an Execute that says so) — write the `.md`:
  ```bash
  DM ds-rows <mocks dataset> --match '{"key": "<slug>"}' > <scratch>/row.json
  "$FLOWPAD_PYTHON" -I <skill>/scripts/test_md.py <scratch>/row.json <repo root> [--replace]
  ```
  An existing file needs `--replace` (it keeps the id). Show the file, list `screens_without_expect`, and stop: the mock stays in the mock project (no Save to
  repo), the `.md` is the scenario from now on, and nothing is committed unless asked.

## `mockify guide` — a journey someone follows, not one someone reviews

"Show them how to do it": the same tree, captures and build, read by the person who will DO the steps. Set
`guide: true` on the mock row and write, per node, **`do`** — the instruction, in the reader's language and words
("Press the Claude row"). Nothing else changes: `tree.py` refuses a guide node with no `do`, and a screen that carries
`changes` or `decisions` (a guide shows the product as it is).

- **The page opens with the guide bar** (`assets/journey-bar.md`, "Guide mode"): the node's `do` as its title and
  as a callout beside the button to press. The last node has no Next, so its `do` says what
  happens next outside the screen.
- **A step that may not apply** gets `skip` — the question that says when ("Already signed in?"); the bar offers
  "… Skip to n", the next node without one.
- **One file, no Flowpad behind it.** A guide reads no row and saves nothing, so `index.html` is sent as it is
  (`flow conversation send … --file`); every file under the mock folder is inlined by the build.
- Capture in the reader's language, and replace your dev instance's names with theirs IN the capture script
  (never by hand in the built page). Say in the reply which names are look-alikes.
- The reader does not approve or comment: there is no build list for a guide, and no Save to repo.

## The mock project is a temp folder

`$TMPDIR` is emptied by macOS on an update or a restart — the mock, its captures and your build scripts go with it
(the mock row and the feedback rows survive: they live in Flowpad). So: keep the scripts that make the screens
(harness, fixture, change builders, capture) INSIDE the mock folder, not in a session scratchpad; when the person
has walked it once, say in one line that it lives in a temp folder and offer **💾 Save to repo**. If it is gone,
rebuild from the row: re-capture the screens, and recover any screen you cannot re-capture from a copy that was
sent or saved (a message attachment holds the whole page — every `<section data-screen>` is a screen).

## Save to repo (only when the person asks)

The popup toolbar's **💾 Save to repo** shows where the mock will go and, on confirm, sends you one line:
`Save mock "<slug>" to the repo: … mock_project.py save <repo> <slug>`. Run exactly that:

```bash
"$FLOWPAD_PYTHON" <this skill>/scripts/mock_project.py save <repo root> <slug>
# {"saved": "<repo>/agentic-assets/webapp/mock-<slug>", "files": [...]}
```

It copies ONE mock into `<repo>/agentic-assets/webapp/mock-<slug>/`: the page and its assets, `mock.json`
(the mock row's value); the page already carries its compiled tree, so it navigates with no datasets. Feedback,
datasets and kinds stay in the mock project. Tell the person the folder and that it is NOT committed —
committing is theirs to ask for.
