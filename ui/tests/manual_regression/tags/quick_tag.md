---
id: 6dc50239-d111-4888-91ad-03cd77a27ea1
---

# Quick tag edit

One small menu changes a tag wherever it is shown. What jsdom cannot prove: that every operation ends in the file and in
the database, that a rename reaches everything that has the tag while its document is open with unsaved edits, and that
the pencil in a Stream Inbox row opens nothing else.

## Setup

A running instance (`scripts/instance_ctl.sh launch dev-1`). Then, from `ui/`:

```bash
FLOW_INSTANCE=dev-1 VITE_PORT=5001 LOCAL_SERVER_PORT=6001 npx playwright test \
  --config=tests/manual_regression/tags/playwright.config.ts quick_tag
```

Each test makes its own tags and document, and deletes them. The messages come from the Telegram loopback double
(`automations/telegram-double.ts`) and stay, so use a disposable instance. The tags are in the branch messages are
classified into (`stream_inbox` unless the instance was changed), so the message's menu lists them.

## Tests

### 1. Another tag, on a statements card and on a message

The thing has `billing.refunds`; `refunds.partial` and `shipping` exist too. From the pencil in its tag:

1. Click `partial`. **Expect** the existing child.
2. Click `refunds`. **Expect** the parent.
3. Click `shipping`. **Expect** the sibling of the parent.
4. Type `refunds`, Enter. **Expect** the tag found by its name.

After each step the file (card) or the database (message) is read, not only the screen.

### 2. A new tag, on both

1. Type a new name. **Expect** it offered under `refunds`, beside it and beside `billing`; Enter puts it under `refunds`.
2. Type another and take the one beside `billing`. **Expect** a new sibling of the parent.
3. Type another and take the last one. **Expect** a completely new tag.
4. Nothing typed: click **+ New tag beside** the tag, type a name, Enter. **Expect** it beside the tag. The same with
   **+ New tag under**. **Expect** it under the tag.

### 3. A rename reaches everything, with unsaved text in the document

1. Two documents of a project have the same tag. In the **Editor** of one, write a line and rename the tag at once.
   **Expect** "Renames it in 2 places" once the name was changed, not before.
2. **Expect** the line and the new name in the file, the new name in the other document, the statements as they were, and
   `partial` moved along.
3. Rename it back. **Expect** the old name everywhere.

### 4. The other places

1. In the Stream Inbox row, the pencil changes the first tag. **Expect** no tag menu of the message, and its other tag kept.
2. In the message's tag menu, **+** adds one and × takes one off.
3. In the details of a document with no tag, type a name. **Expect** it in the document's file.
4. On a new automation, the pencil changes the tag it waits for.
