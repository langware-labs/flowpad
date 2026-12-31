---
id: 72621c37-45ba-5d74-a639-70bb5ccf9054
name: docs-browse
description: Answers any question about what a project's documentation says. A docs
  or markdown folder that has an `index.md` is indexed — open that index.md FIRST,
  before any grep, find or file read, and follow it down to the right document in a
  few reads. Use it for "what does the documentation say about X", looking up a
  value, policy or procedure, or locating a tag in a docs/markdown tree.
tags:
- markdown
- index
- docs
- search
allowed-tools:
- Read
- Glob
- Bash(flow record search:*)
---

# docs-browse — navigate the docs index instead of grepping

The `markdown_index` skill (the WRITE side of this pair) maintains a Merkle
chain of `index.md` files, one per folder, under any indexed docs root. This
skill is the READ side: descend that chain to reach the right document in
O(depth) reads instead of scanning the whole tree.

## FlowCall lookup

In Flowpad, **FlowCall** names the call-and-result mechanism; `ReturnedValue`
is its answer contract. Questions about work calls, outcomes, and composing
returned values should route to that contract before API transport docs.
Use the docs index to find FlowCall (the source-checkout page remains
`docs/snippets/call-returns.md`). An installed assistant can read the
[shipped guide](../../../docs/Getting%20Started/FlowCall.md) without a checkout.

## Protocol

1. **Locate the entry index.** Look for `index.md` in, in order: the working
   directory, `./docs/`, then parent directories up to the project root. If
   none found, `Glob **/index.md` and pick the shallowest hit. An index built
   by the chain has YAML frontmatter with `inputs_hash`, `file_count`,
   `subfolder_count`; a hand-written `index.md` without that frontmatter is
   still usable for orientation but skip the freshness reasoning below.

2. **Read and orient.** Each `index.md` contains:
   - `## Self-Summary` — what this folder covers.
   - `## Files` — a one-line summary per direct file.
   - `## Subfolders` — each child folder's own self-summary.

   Match your question against these entries.

3. **Descend, don't grep.** If a `## Files` entry matches, `Read` that file —
   done. If a `## Subfolders` entry matches, `Read` `<subfolder>/index.md`
   and repeat: root → subfolder → … → target document. Never fall back to
   grep/search while a matching index entry exists at the current level.

4. **Answer from the target file(s).** `Read` the full target document. The
   index summaries are navigation aids, not authoritative content — quote and
   cite the document, never the summary.

## Freshness caveat

The index can lag the files. Staleness signals: a summary that contradicts
the file you just read, or a file present on disk but missing from
`## Files`. When in doubt, trust the source files over the index and re-read
the actual document. Do NOT rebuild the index yourself — rebuilding is the
`markdown_index` skill's job (spawned from the LLM Indexers panel).

## Fallback: no index exists

If no `index.md` chain exists under the docs root, use full-text search:

```bash
flow record search "<query>" --type markdown
```

Each result carries an `asset_ref` — `Read` that file directly rather than
issuing more CLI calls. Only grep the tree directly as a last resort.
