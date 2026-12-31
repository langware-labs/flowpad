---
id: 0f6b7a52-4c0e-4b57-9f0a-6d2f7a1c93be
---

# The tag map

`/langit map <subject>` shows the tags of a subject on a screen beside the chat. A new tag is only in the map's file until
the person approves it. What jsdom cannot prove: that the file an agent shows opens in the screen, that what the person does
to a new tag is in that file and nowhere else, and that each operation on the project's tags ends in the files and in the database.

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

The project has `leftover.missing.test` on `Gift cards`, and the two tags above it. The map also has the new `leftover.fragile.copy` (both documents) and
`leftover.fragile.guess` (one).

1. **Expect** the tab to be called by the subject, the tag that exists with its status and one document, two `new` ones and
   their new parent, and a project with no new tag.
2. **Edit** `test`: the name `auto-test`. **Expect** "Renames it in 1 place", and after **Save** the new name in the document's file.
3. **Edit** the new `leftover.fragile`: the name `leftover.weak`. **Expect** both tags under it renamed too, in the map's file only.
4. **+** on `weak`, the name `copy`. **Expect** the reason it cannot be used. The name `date`. **Expect** a new tag with no
   documents.
5. While `date`'s form is open and has a description, change the map as the agent does and show it again. **Expect** the
   agent's change on the screen, and the form as it was left. **Save**. **Expect** both changes in the file.
6. **Delete** `guess`. **Expect** it out of the file. Open `copy`'s documents and click one. **Expect** the document in its own tab.
   Back. **Expect** `copy` still selected. Reload. **Expect** no `guess`.
7. **Drag** `date` onto `missing`. **Expect** it there in the map's file, with no question, and drag it back. Drag `auto-test` onto
   `leftover`. **Expect** the question "Move tag", and after **Move** the new name in the document's file.
8. Click the dashed icon of the new group `leftover.weak`. **Expect** it full, and only it in the project, as
   `stated`, and the tags under it still `new`. The same on `copy`. **Expect** it in the project and in both files, and `date` nowhere.
   Click the full icon of `leftover.weak`. **Expect** only it dashed and `new` again. The same on `copy`. **Expect** the project, the
   documents and the map as they were.
9. **Delete** the new group `leftover.weak`. **Expect** the tags under it still there, and its place only a name, with no status. Give it a
   description with **Edit**. **Expect** it `new` again, and not in the project.
10. **Expect** "Approve all 3" on `leftover.weak`. **Approve** `copy` with its button. **Expect** it and the new group above it in the project.
11. **Delete** `auto-test`. **Expect** it on the map with no status, and its name still in the document.
12. **Approve all**. **Expect** "All 6 tags are saved", and no document left in the map's file.

### 2. Two maps that cannot be shown

A map with a tag of Flowpad's own, and one with a document that is not there. **Expect** the script to name the problem,
and nothing opened.
