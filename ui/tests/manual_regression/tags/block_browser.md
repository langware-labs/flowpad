---
id: bc3c84a5-1821-4213-a139-968ce466f24c
---

# What a block depends on, and what uses it

The links on a statements block, and the block browser that shows a block between them. What jsdom cannot prove: that
a link changed on one block shows on the other once it is saved, that a tag renamed in another document is seen here,
and that the way back to a document lands on the block.

## Setup

As in [doc_tag_browser.md](doc_tag_browser.md), with `block_browser` as the scenario. Each test writes its own documents
into the active project, under tags of its own, and deletes them.

## Tests

### 1. From a block to the ones around it, to the tags, and back to its document

1. Open a document in **View**, at a block that depends on `truth` and is used by `scope`.
   **Expect** both by their short names, and nothing to change them with.
2. Click `truth`. **Expect** the block browser on it, "Blocks" in the address, no block on the left, and the first
   block under **Used by** with its statements counted.
3. Click that block. **Expect** one block on each side, and a curve to each.
4. Press **Tags**, then **Blocks**. **Expect** the same tag in the tag browser (filtered to Statements), then this block again.
5. Press **Open in** the document. **Expect** the block at the top of the page, lit. Press **Back**.
6. Click the parent in the path. **Expect** its blocks, starting from the one that depends on none of them.

### 2. Links are added, taken off and repaired on the block

1. In **Editor**, press **+** beside **Depends on**. **Expect** a block that uses this one marked "uses this", and the
   ones already added ticked; neither can be picked.
2. Pick a block. **Expect** it on the block and in the file, right after the tag, and this block under the other's **Used by**.
3. Hover it and press **×**. **Expect** it gone from both blocks.
4. In a second window, change the tag of the block in the other document. **Expect** "truth · not found" here, with
   no reload.
5. Click that and pick the renamed block. **Expect** it in the place of the old one, on the block and in the file.
