---
id: 7267843a-6fe5-4129-8ea4-5ab70fff57c0
---
# A tag's messages marked as read — the walk

The approved mock `tag-markread` in a real browser, driven by `tag_mark_read.md.ts`. Messages come from the
Telegram loopback double (`tests/e2e/channel_doubles.py`); a rule with no condition asks no Decision API, so
nothing else is doubled. Seed: three messages tagged `newsletter` (two unread, one read) and one untagged.

```
scripts/instance_ctl.sh launch auto-7
cd ui && FLOW_INSTANCE=auto-7 VITE_PORT=5007 AUTOMATIONS_SHOTS=/tmp/mark-read-shots \
  npx playwright test --config tests/manual_regression/automations/playwright.config.ts tag_mark_read
```

## 1. The tag menu starts a rule on its tag
- Open the read message's conversation (opening one reads it), its tag menu: no **Automations** list yet.
- **Create new automation** opens `/dock/automations?creating=message&tag=<newsletter>`.

## 2–4. IF tag THEN Mark as read — nothing else until asked
- The tag is filled in; THEN has no step; no "and only if", fast test, Try panel or "Post the answer" switch.
- **+ Condition** shows the sentence and the Try panel; a fresh page hides them again.
- Add step → Mark as read: one step, no move arrows, still no agent extras. Save → `?trigger=<id>`.
- The tag menu now lists it under **Automations**: `newsletter` is a group header with its own **+**, which starts
  another on that tag.

## 5–7. Run on existing
- **Run on existing · 2** (the read and the untagged messages are not counted).
- It opens "Run on 2 messages?"; Cancel runs nothing.
- Run: "✓ 2 marked as read · View run"; both messages become read, the untagged one stays unread; after a
  reload the button is gone (nothing left).
