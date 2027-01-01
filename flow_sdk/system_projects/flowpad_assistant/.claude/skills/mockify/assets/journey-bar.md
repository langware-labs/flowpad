# Journey bar — contract (v2)

`journey-bar.js` is pasted inline, last in `<body>`, in every mock. It is the reviewer's control strip:

**🎯 · ⟲ Restart · ‹ Back · Next › · <screen title / app trail · number · n of N> · ☰ screens · ▶ Execute (n) · –**

**Back and Next never move.** They sit side by side, before everything whose width changes (the title, the changes
switch, the Execute count), and the bar is held by its left edge — so repeated clicks on Next land on Next.

Every popup (☰ screens, feedback, review, approve, save) opens with the same toolbar: **💬 Feedback · Review · ✓ Approve · 💾 Save to repo**, then a muted "Last updated <time> · <ago>" line (the page's `document.lastModified`).

## What the page defines (before the script)

```js
window.MOCKIFY = { tree: {…},          // the compiled mock tree (tree.py compile) — what window.mock walks
                   key: 'github-prs',   // the mock's row key in the mock project's `mocks` dataset
                   project: '<id>' };    // the mock project's id (mock_project.py ensure → project_id)
window.MOCK_BAR_AT = 'bottom';
// build_mock.py also sets MOCKIFY.schemas (the mock project's data_schema folder): when a backend restart left
// the kinds unloaded, the bar applies that folder once and retries instead of switching feedback off.            // real mode: start bottom-right (build_mock.py sets it)
```

## The walk and `window.mock`

`build_mock.py` validates the row's `screens` and `tree` (`scripts/tree.py`), compiles them and writes them into the page
as `MOCKIFY.tree`: `{vars, screens, nodes}` — each screen once, and the nodes in walk order, each with its `screen`,
`highlight`, `num`, `depth`, `parent`, `when` and `state`. It inlines `assets/mock-tree.js` and the flow-js skill's
`assets/session-link.js` (send to the session, copy) before the bar. The first holds the ONE position in the walk:

```js
mock.next()   mock.back()   mock.reset()   mock.go('<node id>')      // each returns false when it cannot move
mock.click('<button id>')                                            // a button of the current screen; false: not part of the mock
mock.target('<button id>')                                           // the node that click would land on, or null
mock.current  mock.index    mock.canNext   mock.canBack   mock.nodes   mock.screens
mock.screenOf(node)         mock.firstOf('<screen id>')              // a node's screen; the first node that shows a screen
mock.onChange((mock, how) => …)                                      // how: next | back | reset | go | click | hash
```

**Nothing moves without a click or a key.** Next is the next node, Back the previous, Restart the first. The bar's buttons,
the arrow keys, the address bar's `#<node id>`, a click on a button and the ☰ list all move through `window.mock`; the
bar only paints what it says. There is no timer that moves, loading the comments moves nothing, and the first node is
placed once, before anything loads. The validator proves it on a clock of its own (its "stillness" check).

A click on a button goes: the glowing one → the next node; one that another node of this screen highlights → where that node leads;
any other → the first node that shows the screen it `opens`; one that opens nothing → "Not part of this mock".
The second press of a double click is dropped: it was meant for the screen before.

Screens are `<section data-screen="<id>">`, one per screen however many nodes show it; the bar shows one and hides the
rest (no reloads). A decision shown on a screen is `data-decision="D2"`. The mock row is still read through the
SDK — for the title, session, status and feedback — but never for navigation.

A control says which of the screen's buttons it is: **`data-button="<button id>"`** — and nothing else (no `onclick`; the
validator checks both ways). The bar marks ONE control: the button the node highlights gets `.mk-next` (a soft glow in
the bar's accent, a few gentle pulses unless the reviewer prefers reduced motion); a node with no highlight makes the
bar's own Next glow. It uses `box-shadow`, so a screen's own outlines (an open
decision) stay, with an inner line, so a control that fills a clipping box still shows it. In a window too narrow for the
screen the page shifts just enough to show that button. Anything else on a screen that looks clickable (a pointer cursor, a form field) is not part of the
mock: a click on it shows "Not part of this mock" beside it instead of silently doing nothing; `data-dead` also
dims it, and `data-live` exempts a part the page handles itself. The reviewer can switch the highlight off at the bottom
of the screens list (remembered for the session). The ☰ list is the walk: one row per node, numbered 1, 2, 2.1, 2.1.1 and
indented, each with the button to press, NEW tags and what changed on the way (`ticket=picked`).

**Who and on what.** The bar's first chip says whose screen it is and its device — `👤 Noa · runs the support
center · 🖥` (📱 iPhone / 📱 Android on a phone screen) — from the row's `personas` (`{id, name, role}`) and each screen's `persona` / `device` (absent =
the mock's `persona` / `device`). When the persona changes from one screen to the next the chip flashes, so a jump
between people is never silent. The screens list and the feedback markdown carry the persona too. `build_mock.py`
also stamps `data-persona` on each section.

## Data, through the Flowpad SDK

SDK rules for the bar's code: the **flow-js** skill. The bar imports `/sdk/flowpad-sdk.js` (the page must be served by Flowpad — `flow app serve`), runs
`initSdk()`, resolves the project from its own URL (`resolveAppHost`), and finds the datasets by kind:
`Dataset.forKind('mockify.mock' | 'mockify.feedback', projectId)`. It never computes an id or writes files.

| reviewer does | the bar writes |
|---|---|
| 💬 → text (+ decision chip, + 📎 / pasted image) → **Save** | `append` one `mockify.feedback` row: `mock` = the mock row's `ref`, `node` (the stop of the walk it was made on), `text`, `decision?`, `screenshot?` (a `data:image/…;base64` URL — stored as `input/screenshot.png`), `status: open`, `created`; key `<mock>-<node>-<base36 time>` |
| 🎯 → point at an element (hover outlines it, Esc cancels) → the feedback box opens on it → **Save** | the same row, plus `anchor` (`mockify.anchor`: a `selector` from the screen's `[data-screen]` or an id, the element's `label`, its `html`, its position `x y w h`) and `element_shot` (the element drawn through an SVG `foreignObject`, best effort: no picture for a big subtree or a cross-origin image) |
| ✕ on an open comment | `deleteRow(key, {expected: version})` |
| **▶ Execute (n)** on the bar | what **Send to <session>** below does, for the open comments — no review first — then asks the host to open the session's tab (`navigateHost`); greyed with none open or no session |
| **Review** (popup toolbar) | nothing yet: opens the review panel — the open comments as ONE markdown document (node by node in walk order; each with its decision, the element it is on and its selector, and the paths of its images under the mock-feedback dataset folder), with **📁 Open folder** (the mock row's `folder`, shown in Finder / Explorer through the compute node), **⧉ Copy** and **Send ▶** |
| **Send to <session> ▶** | (like ▶ Execute, it then opens the session's tab) uploads **that same markdown** as a file into the mock's `session` input folder and SUBMITS one line pointing at it (`submit`: types it, then a discrete Enter — a queued or multi-line prompt can sit unsent in a terminal session's input box); `Send again` re-delivers the already-sent markdown the same way. Then, for new comments, `putMany` the open rows to `submitted` (with their versions) and the mock row to `status: submitted` |

A comment on an element shows as a numbered **bubble** at that element (at its saved spot when the selector no
longer finds it; grey once submitted); a click on the bubble opens the comment and outlines the element.

The bar reads the mock's comments in one query (`match: {input.mock: <ref>}`) — the badge counts the
`open` ones, the panel lists this node's — and reads again on `onRowsChanged`, never on a timer or a
move.

## Controls

**Restart** goes to the first node. **Back / Next** and ←/→ move exactly one node; ☰ reaches every node;
browser Back/Forward walk the screens visited; arrows are ignored while typing. Every panel (screens, feedback) closes with its ✕ or Esc;
the comment typed so far stays until Save, and a successful Save closes the panel
back to the clean bar (the comment shows as its bubble and in ▶ Execute (n)). Drag by ⋮⋮ (kept on
screen, panels open upward when the bar sits low); – minimises to `🎯 · n of N` (+ restores). Position
and minimised state are kept for the session (sessionStorage, guarded). The bar **contrasts with the screen behind
it** (it samples the real background: light bar on a dark screen, dark on a light one), re-checked on
every move, drag and resize. Hidden `[data-screen]` sections stay hidden even if styled `display:flex`.
`mockifyGo('<node id>')` moves the walk from the page's own script (an unknown id warns, stays put). Under
640px wide the labels and app trail drop. The bar lives in a shadow root: the mock's CSS never restyles it.


## Existing vs new — the UI diff (v4)

Every screen carries a tag, on the screen (top centre) and in the bar's title: **EXISTING** (`tag` absent or
`existing`; `EXISTING · N changes` when it has some) or **NEW** (`tag: new`). A NEW screen carries no changes (`tree.py`
refuses them).

A screen's `changes` (`mockify.change`), on an EXISTING screen, are drawn as a diff. The screen carries, per change, the
today element `[data-change="<id>"]` and its suggested version `<template data-change-after="<id>">` next to it
(empty = removal; an `.mk-anchor` today element = addition). The view, global and kept for the session:
- **Diff** (default): the template is cloned in after the today element; today is outlined red, the clone green
  (a removal: red, struck through). Each side carries a small circle in its colour with the change's number in git-diff notation — `−2` on today, `+2` on the suggestion;
  its tooltip says the whole thing — `Change 2 · 3 elements removed — <title>`, `… 1 element instead — …`,
  `… added — …`, then the note and the verdict. A rejected change's circles get a red ✕. A block-level
  changed element gets room above it (`.mk-roomy`) so its label covers nothing; labels never sit on each other.
- **Today**: the screen as it is. **After**: the screen as it would ship. Both are CLEAN — no outlines, no labels
  (the EXISTING / NEW tag stays); only **Diff** is annotated.
- A `screen` change: a green `+n ↗` circle on the control that leads there (tooltip: `Change n · opens a NEW screen — <title>`).
- **The label is the verdict**: a click opens the card — the change (title, type, note), **Approved / Rejected**
  (approved by default; a rejected label gets a red ring), options to pick, a comment, Save → a `mockify.feedback`
  row with `change`, `vote`, `choice`. A screen change's card has **Open the new screen ↗**.
- **Changes out of view**: "↓ N changes below" / "↑ N changes above" scrolls to the nearest one; the `N changes`
  counter walks them one by one. Execute sends the rows; a change with no row is approved.
  A verdict belongs to the screen: given on one node, it shows on every node of that screen.

## Approve

- **✓ Approve** shows what approving means (screens, changes to build, changes rejected) and is disabled while a
  comment that says something is not `addressed` — a verdict with no words (Approved / Yes / the option picked) asks
  nothing of the builder and never blocks.
- On confirm it puts the mock row with `status: approved` and `approved_at` (now, ISO), then sends the session one
  line: `Mock "<slug>" is approved: … build_list.py make, then mockify plan (SKILL.md "Approve")`.
- An approved mock shows `· ✓ approved` in the bar. Saving a comment or a change verdict on it puts the row back
  to `in_review` and removes `approved_at`; the feedback panel says so before the save.

## Guide mode (`MOCKIFY.guide`)

`build_mock.py` sets `MOCKIFY.guide` from the row's `guide`. The page is then a guide someone follows:

**⋮⋮ · ‹ Back · Next › · <the node's `do` / n of N> · <skip> · ☰ steps · –**

- The title is the node's `do`; the reviewer's controls, the EXISTING / NEW tags and the persona chip are not drawn.
- The button to press still glows, and a callout — its place in the walk and `do` — sits beside it: on the side
  with room, or just above a control as wide as the screen.
- A node with `skip` shows "<skip> Skip to n": the next node that has none.
- The last node has no Next.
- The bar never imports the SDK: no row, no feedback, no Execute. It is not pinned by its left edge, because its
  width changes with every instruction.
