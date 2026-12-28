---
id: 0f6b7a52-4c0e-4b57-9f0a-6d2f7a1c93be
---

# The tag map

`/langit map <subject>` shows the tags of a subject on a page beside the chat. A new tag is saved only when the person
approves it. What jsdom cannot prove: that the page an agent shows opens on its map and keeps what the person decided,
that nothing is saved before Approve, and that each operation ends in the files and in the database.

## Setup

A running instance (`scripts/instance_ctl.sh launch dev-1`). Then, from `ui/`:

```bash
FLOW_INSTANCE=dev-1 VITE_PORT=5001 LOCAL_SERVER_PORT=6001 npx playwright test \
  --config=tests/manual_regression/tags/playwright.config.ts tag_map
```

The test makes a project with two documents and three tags, a session in it, and shows the map with the skill's own script,
as the agent does. No model runs. It deletes all of it.

## Tests

### 1. From the map to the project

The project has `debt.missing.test` on `Gift cards`, and the two tags above it. The map also has the new `debt.fragile.copy` (both documents) and
`debt.fragile.guess` (one).

1. **Expect** the tag that exists with its status and one document, two `new` ones and their new parent, and a project
   with no new tag.
2. **Edit** `test`: the name `auto-test`. **Expect** "Renames it in 1 place", and after **Save** the new name in the document's file.
3. **Reject** `guess`, open `copy`'s documents and click one. **Expect** the document in its own tab. Back. **Expect** the list still
   open. Reload. **Expect** `guess` still rejected.
4. **Approve** `copy`. **Expect** it and the new `debt.fragile` in the project as `stated`, it in both files, and `guess`
   nowhere.
5. **Undo** `guess`, then **Approve all**. **Expect** it on its document, and "All 6 tags are saved".

### 2. Two maps that cannot be shown

A map with a tag of Flowpad's own, and one with a document that is not there. **Expect** the script to name the problem,
and no page.
