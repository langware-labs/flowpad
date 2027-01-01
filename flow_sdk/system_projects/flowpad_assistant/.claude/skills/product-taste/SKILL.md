---
id: 9f0e2b73-83b5-4f8a-af18-bd1a45a1dcb2
name: product-taste
description: >-
  Product judgment for anything a person sees and clicks: what belongs on the screen, what to
  leave out, what the one main action is, what the words say, and what happens when it is empty,
  slow or broken. Use it BEFORE adding or changing a screen, dialog, menu, form, button, setting
  or UI text — including a small "add a button here" in the middle of a conversation — and when
  asked "is this screen good", "what is unnecessary here", "make it simpler". mockify loads it to
  plan and check its screens. NOT for palette, type or visual style (frontend-design), a clickable
  mock (mockify), or pass/fail browser testing (web-tester).
---

# product-taste — decide what belongs on the screen

Working is the floor. This skill is the judgment above it: the person gets what they came for, and
nothing on the screen is in their way. Size it to the change, and keep the thinking to yourself:
the user sees a better screen, not a checklist.

| change | do |
|---|---|
| a button, a menu row, a field, a text | "One control" |
| a screen, a dialog, a flow | "A screen", then "One control" for each control on it |
| "is this screen good?" | look at the running screen, then report the problems, worst first, each with its fix. Change nothing until asked |

## One control

Open the screen it goes on (its code, and the running app when it is up), then answer:

1. **Is it needed?** Can a better default, or doing it automatically, remove the need? Does a control
   that does this already exist? If so, propose that in one line.
2. **Where does the person look for it?** Next to the thing it acts on, where the product puts its
   siblings. Rare or advanced → the existing menu, not the main row.
3. **How loud?** One main action per screen. A new control is quieter than it, unless it replaces it.
4. **What does it say?** The verb and the thing: "Delete project", not "OK" or "Submit". The same word
   the product already uses for this, all the way through: "Publish" ends in "Published".
5. **What happens after the click?** Something visible at once; no second run from a double click; a
   failure that says what to do next; undo for what can be undone, a confirmation only for what cannot.
6. **When can it not be used?** Hide it if it never applies here. Disable it, with the reason on hover,
   if it will apply later.

## A screen

**Before the code**
- Say in one sentence why the person came: "check that my agent is working". Needs an "and"? It may
  be two screens.
- Pick the one main action that follows from that sentence.
- Find the closest existing screen in the product and reuse its components, places and words.

**While building**
- Order by what the person needs first, not by the data model. A field in the API is not a reason to show it.
- For every element ask what is lost without it. Nothing → take it out.
- Decide for the person when a good default exists. A setting is a decision handed to them.
- Show names, not ids; "2 hours ago", not a raw timestamp; what is broken before what is fine.
- Build every state that can happen: loading, empty (what this is, and the action that fills it), error
  (what happened, and the way out), one item, very many, very long text, no permission.

**Before saying it is done**
- Open it and walk it as someone who has never seen it, with realistic data. Every hesitation is a problem to fix.
- Look once more for one thing to remove.

## Whose decision it is

- **The user's explicit request wins.** If you think it hurts the screen, say so in one line with the
  alternative. Build what they asked for unless they change it.
- **Stay in scope.** Judge what you are adding. A problem you notice elsewhere goes in the reply; do
  not fix it unasked, and never remove an existing control unasked.
- **The project's own rules win** over this skill: its design system, its CLAUDE.md, an approved mock.
- Report only a choice the user would want to know about ("put it in the ⋯ menu, next to Rename").

## Example — a list of agents

- **Without:** a table of id, created date, status, version, and five buttons on every row. No agents: an empty table.
- **With:** name, whether it works, when it last ran. A broken one comes first, with "Fix"; the rest is
  in the row's menu. No agents: one sentence and "Create your first agent".
