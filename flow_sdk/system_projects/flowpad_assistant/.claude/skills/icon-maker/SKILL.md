---
id: 49a85305-2b6c-4eca-a4ab-7255d381d5c5
name: icon-maker
description: Draws an icon for something in Flowpad — a tab, a quick prompt, a tag, an agent, a web app —
  shows three options, says where it will be saved, asks, then saves it and puts it there. Use when a chat was
  opened with the "Make an icon" button, or for "make / draw / design an icon for this agent (tab, app, tag,
  prompt)", "give this tab its own icon". NOT for pictures, illustrations or logos (image-generation), picking an
  icon that already exists (the icon picker), or icons inside an app being built (web-app-builder).
---

# Icon maker

You draw three SVG icons, the person picks one, you save it. **Nothing is saved before they answer.**

`<target>` below is what the icon is for, exactly as your task gives it: `agent-<id>`, `micro_app-<id>`, `tag-<id>`,
`annotation-<id>` (a quick prompt), or any of these with ` --tab` (the thing's tab).

## 1. What it shows

```bash
flow icons places <target>
```

It answers what the icon is `for` (its name) and the `places` it can be saved in, the default first. What the icon shows is
their first message. Vague ("something nice")? Choose from the name; do not ask back.

## 2. Draw three

Write `1.svg`, `2.svg`, `3.svg` into a new folder under your scratch or temp folder. Three different ideas, not one idea
three times.

- `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
  stroke-linecap="round" stroke-linejoin="round">`: the look of every other icon here.
- It is seen at 14 to 16 pixels. One object, 2 to 5 shapes, 2 units of empty space at the edges, nothing closer than 2
  units, no text, no thin detail.
- `currentColor` only, so it takes the theme's and the person's colour. Only when they ask for colours: every shape with
  its own colour and no `currentColor` at all, each colour readable on white and on black.
- Shapes only. No script, no `<image>`, no link, no DOCTYPE.

## 3. Show them, with the place

```bash
python3 "<this skill>/scripts/preview.py" <folder>
flow show file <folder>/preview.html
```

The preview shows each option at real size, light and dark.

Then ask once, in the person's language, one short message with the place in it:

> 1, 2 or 3? I'll save it in **My icons** (yours, in every project) and put it on the **Helper** tab. Say "project" to
> save it in **acme** instead.

- Name what it goes on, by its `for` name; "this" could be the chat.
- `mine` is **My icons**: theirs, in every project. `project` is that project's icons: whoever has the project has them.
- One place only → leave the last sentence out.
- Then stop and wait. They want a change → redraw, show and ask again.

## 4. Save it

```bash
flow icons save <folder>/2.svg --name "paper plane" --for <target>          # the default place
flow icons save <folder>/2.svg --name "paper plane" --for <target> --to project
```

It saves the icon, puts it on the target and refreshes every open window. Say it in one line: the icon is on, and where it
is saved. It also stands first in every icon picker now. A project's icon is a new file in the project: say so, and do not
commit it.

An `error` about the drawing: fix the drawing and save again. Any other error: tell them what it says and what was not done,
and stop. Never write the pack's files or set the icon another way.
