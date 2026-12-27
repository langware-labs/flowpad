---
id: 86f216b3-d957-414e-b060-728a8e4cf9e7
---

# A statements doc and the tag browser

From a block's tag to everything with that tag, and back to the block. What jsdom cannot prove: that the document
really scrolls to a block that is drawn late, that Back puts the reading place back, and that a document turns into
Statements everywhere when its first block is saved.

## Setup

A running instance (`scripts/instance_ctl.sh launch dev-1`). Then, from `ui/`:

```bash
FLOW_INSTANCE=dev-1 VITE_PORT=5001 npx playwright test \
  --config=tests/manual_regression/tags/playwright.config.ts doc_tag_browser
```

Each test writes its own documents into the active project, under tags of its own, and deletes them.

## Tests

### 1. From a block to its tag, and back to a block

1. Open a statements doc in **View** and click the tag on its block.
2. **Expect** the tag browser on that tag, filtered to **Statements**: the doc by its title, with
   `2 statements · 1 stated, 1 proposed`.
3. Click the parent tag. **Expect** the same filter, and the second doc too, each once.
4. Click **All**. **Expect** no type in the URL.
5. Click the second doc. **Expect** its block at the top of the page, lit, and no `at` left in the URL.
6. Scroll down, click the tag of the block there, press **Back**. **Expect** the doc where it was left.

### 2. The pencil changes the tag

1. In **Editor**, press the pencil beside the tag, then press it again. **Expect** the menu to open, then close.
2. Open it and pick another tag. **Expect** the new tag on the block and in the file.
3. Click the new tag at once. **Expect** the tag browser to list both docs that have it.
4. Change the tag in the file from outside, press **Back**, click the block's tag.
   **Expect** the block to show the tag from the file, and the browser to list the doc under it.

### 3. A plain document becomes Statements

1. Open a document with no statements. **Expect** the document icon in the address bar.
2. In **Editor**, write a statements block.
3. **Expect** the Statements icon in the address bar and on the document's tab, with no reload.

### 4. Return to a place on the map

1. Open **Map**, zoom in and switch between light and dark themes. Labels should stay readable at the same zoom.
2. Search for a tag, pan it off centre and click it. **Tags** should show that exact path.
3. Go **Back**. The tag should be where you left it, at the same zoom. Check **Forward** after going back again.
4. From **Tags**, click **Map**. The selected tag should be centred.
