# An automation from a message's tag — the walk

In a real browser, driven by `tag_to_automation.md.ts`. Messages come
from the Telegram loopback double; the agent is scripted (`tests/utils/automation_helper_behavior.py`) but runs the
skill's real commands, so what it proposes, saves and switches is the product's answer. The coding CLIs are
stand-ins that record any launch: a real agent starting fails the last test.

```
MESSAGE_TAGS_SPECS=tag_to_automation bash scripts/test_message_tags_browser.sh
```

Seed: Tom's message tagged `intro`, no automation on it; Dana's tagged `refund` and `urgent`, with three automations,
one of them failed; Noa's with no tag.

## 1. By hand
- Tom's tag opens a menu with **Create new automation** and the wand. No **Automations** list. **Advanced** is closed.
- Advanced holds Classify, Edit tags… and Done. Closing and opening the menu closes it again.
- In a short window the menu goes where there is room, and Done is in view.
- Create new automation → the tag is filled in, no step yet. No chat on the page, only **Open in Vibe**.
- Add step lists Mark as read, Archive, Find the pull request, Run a script, Run an agent, Prompt. Archive → Save.
- Back in the Stream Inbox, the menu open, the automation listed under **Automations**. It is on.
- A new message with that tag leaves the Stream Inbox.

## 2. With the Vibe button
- Wand (double click) → Vibe: one chat that asks "What should happen with messages like this?", and beside it a new
  automation with the tag filled in. Nothing runs, and the row says nothing.
- Back to the Stream Inbox: the row says nothing. The wand again → the same chat.
- Ask for a reply and an archive: Stop is there, and the two steps fill in.
- Type a condition while it works: it stays when the turn ends. "What does it do?" → the answer has it. Nothing is saved.
- Reload → the same chat, the same page, the steps still there.
- Save → still in the chat; the page is the saved automation, on; the row is quiet.
- "Automations" at the top of the page, then Back: never out of the chat.
- The automation's own page → **Open in Vibe** → the chat that made it.

## 3. The chat can do what the page can
- "Archive them. Save it and turn it on." While it works, the message's row says "Automating…".
- Back in the chat: saved, on, and the page beside is the saved automation.
- A new message with that tag is archived.
- "Turn it off" → the switch on the page goes off.

## 4. A failed automation
- Dana's menu lists 3 under **Automations**; the list says which one failed, and opens its run, then the automation.
  In a short window this menu too stays whole and in view.
- **Open in Vibe** → "Why did it fail?" → the script's own error, and a fix in the form. The saved automation has not
  changed.
- Save stays in the chat. "Back to message" → the Stream Inbox, with the menu of Dana's tag open.

## 5. No tag, from the message itself
- Noa's menu says "No tags yet". The wand on the message → Vibe, no tag filled in. The ⋮ item → the same chat.

## 6. The chat cannot start
- It says why, and the wand works the next time.

## 7. The tag has automations already
- Dana's tag → Create new automation: beside the form, "Already on refund" with what each one does. Add an Archive step.
- Open one from the list: it is in the form, and marked in the list. Add Mark as read, then open another: the first says
  "Not saved". **New automation** → the new one, its Archive step still there.
- Browser Back, twice → the first one, its new step still there. Save → the message, its menu open. That automation
  changed, and no new one was made.
