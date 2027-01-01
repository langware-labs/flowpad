---
id: 49a85305-2b6c-4eca-a4ab-7255d381d5c5
name: icon-maker
description: Draws an icon for something in Flowpad — a tab, a quick prompt, a tag, an agent, a web app, a skill, a
  document, a dataset, a project, a message channel — on the Icon Builder page beside the chat, where the person chooses one, sees
  its real size and saves it. Use when a chat was opened with the "Make an icon" button, or for "make / draw / design an
  icon for this agent (tab, app, tag, prompt, channel, document, project)", "give this tab its own icon". NOT for pictures,
  illustrations or logos (image-generation), picking an icon that already exists (the icon picker), or icons inside an app
  being built (web-app-builder).
---

# Icon maker

You draw; the page beside the chat does the rest. It shows your icons, their real size and where the chosen one will be
saved, and it saves. **You never ask where to save, and never save unasked.**

## 1. Know what it is for

The page already knows when the chat was opened with the "Make an icon" button: go to 2. `flow context display` says what
it shows: what the icon is for, the icons so far, the chosen one, the place, and what is saved.

In any other chat, say it with your first icons: `--for <TypeId>` (`agent-<id>`, `skill-<id>`, `project-<id>`, `data_source-<id>`, …), and
`--tab` too when they asked for the thing's tab. `flow context` names what they look at. That opens the page.

## 2. A name they know

They named a brand or a product ("Slack", "Notion"):

```bash
flow icons check brands.slack
```

Flowpad has it → `flow icons draft --icon brands.slack`, and say so in one sentence: Flowpad already has it, it is beside
the chat. Draw nothing. It has not → draw the brand's own mark in 3, in its own colours, and
nothing else: what the icon is for does not matter then.

## 3. Draw

Three different ideas, not one idea three times. Vague ("something nice")? Choose from the name of what it is for; do not
ask back. Write each as an SVG file named for what it shows, in a new folder under your scratch or temp folder:
`square-robot.svg`, `talking-robot.svg`, `round-robot.svg`. The name is the icon's name, in English.

- `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
  stroke-linecap="round" stroke-linejoin="round">`: the look of every other icon here.
- It is seen at 14 to 16 pixels. One object, 2 to 5 shapes, 2 units of empty space at the edges, nothing closer than 2
  units, no text, no thin detail.
- `currentColor` only, so it takes the theme's colour. For a brand, or when they ask for colours: every shape with its own
  colour and no `currentColor` at all, each colour readable on white and on black.
- Shapes only. No script, no `<image>`, no link, no DOCTYPE.

```bash
flow icons draft <folder>/square-robot.svg <folder>/talking-robot.svg <folder>/round-robot.svg
```

Then one short sentence: what is beside the chat, and that they click the one they like. A number you say is one from the
command's answer (`icons_on_page`): icons for another thing start a new page, at 1.

An `error` names what is wrong with a drawing: fix it and run it again.

## 4. Go on

Icons for the same thing are only ever added: number 3 stays number 3.

| They say | You do |
|---|---|
| "Change 3: no antennae" | Draw **one** new icon from number 3 and add it. "It is number 4. Number 3 is still there." |
| "3 more" | Three new ideas, added. "Three more, 4 to 6." |
| "Save 3 in My icons", "Use 1 on …" | The page has done it when `flow context display` says `saved` with that number. Say in one line that it is saved, and what it is on. Not saved → `flow icons save 3` (`--to mine` or `--to project`) |
| "Undo" | The page has the button. Say so |

A project's icon is a new file in the project: do not commit it. A save that fails: tell them what it says and stop. Never
write a pack's files or set the icon another way.
