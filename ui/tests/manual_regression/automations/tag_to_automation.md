# An automation from a message's tag — the walk

The approved mock in a real browser, driven by `tag_to_automation.md.ts`. Messages come
from the Telegram loopback double; the agent is scripted (`tests/utils/automation_helper_behavior.py`) but runs the
skill's real commands, so what it proposes, creates and is refused is the product's answer. The coding CLIs are
stand-ins that record any launch: a real agent starting fails the last test.

```
MESSAGE_TAGS_SPECS=tag_to_automation bash scripts/test_message_tags_browser.sh
```

Seed: Tom's message tagged `intro`, no automation on it; Dana's tagged `refund` and `urgent`, with three automations,
one of them failed; Noa's with no tag.

## 1. By hand
- Tom's tag opens a menu with **Create new automation** and the wand. No "You have …" line. **Advanced** is closed.
- Advanced holds Add tag, Classify, the tag list, Edit tags… and Done. Closing and opening the menu closes it again.
- In a short window the menu goes where there is room: only the tag list scrolls, and Done is in view.
- Create new automation → the tag is filled in, no step yet, the helper is one line at the bottom.
- Add step lists Mark as read, Archive, Run a script, Run an agent, Prompt. Archive → Save.
- Back in the Stream Inbox, the menu open, "You have 1 automation". It is on.
- A new message with that tag leaves the Stream Inbox.

## 2. With the wand
- Wand → the prompt card in the same place → Automate: the menu closes, the row says "Automating…".
- The chip goes when the automation is made. It is on.

## 3. With the helper
- Ask for a reply and an archive: the helper works where it is, Stop is there, the two steps fill in.
- Nothing is saved. A reload keeps the steps and the chat.
- "Save it for me" → it says to press Save; still nothing saved.
- Save → the Stream Inbox. The automation's own page has the same chat.

## 4. A failed automation
- Dana's menu: "You have 3 automations"; the list says which one failed, and opens its run, then the automation.
  In a short window this menu too stays whole and in view.
- "Why did it fail?" → the script's own error, and a fix in the form. The saved automation has not changed.
- Save: back in the Stream Inbox, with the menu of Dana's tag open.

## 5. No tag
- Noa's menu says "No tags yet". Create new automation → no tag filled in, the helper is there.
