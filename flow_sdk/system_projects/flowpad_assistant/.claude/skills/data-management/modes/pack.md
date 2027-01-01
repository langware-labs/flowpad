# Mode: pack — rows and their viewer in one HTML file

> **Ground rules (inline by design):**
> **1. Prove it in a probe first** (`references/probe.md`) — nothing lands in the
> user's project until the same files passed there; report the exit codes and read-backs.
> **2. An unknown kind is silently `Any`** — send one deliberately bad value; it MUST be refused.
> **3. Address rows by key; never compute an id.**
> **4. Never write a dataset's files by hand** — `dm_ctl` / the SDK, or tell the user the SDK cannot.
> **5. Schemas apply live** with `flow schema apply`; never ask for a restart.
> **6. Never widen a wait, a timeout or a retry to make something pass.**

"Pack these rows", "send this dataset as one file", "an HTML of these 4 accounts": one
self-contained, read-only HTML file — the rows as JSON, the dataset's own viewer and a small
host that runs it. It opens in any browser, offline, with no Flowpad.

```bash
PACK() { "${FLOWPAD_PYTHON:-$(flow instance python)}" "<this skill>/scripts/pack.py" "$@"; }
PACK <dataset folder> <out.html> [--keys k1,k2 | --match '<ds-rows match JSON>'] [--title "…"]
```

- Rows come through `dm_ctl ds-rows` (rule 4 — never the dataset's files). A key that is not
  found, or a dataset with broken rows, stops the pack: fix them first.
- The viewer is the `application.web.viewer` (contract v1) whose `views` name the dataset's
  kind with a `collection` show — the nearest `agentic-assets/webapp/*` from the dataset folder up
  to the project root. It is loaded as a real ES module (its `viewers` and `styles` exports); a
  viewer that imports other files does not pack yet.
  No viewer → stop and say so; build one first (`app` mode).
- The file is a copy: no writes, no rescore, and a later viewer change does not reach it.
  Links to rows that were not packed show as plain values.

**Before handing it over:** open it in the browser (served over http — `file:` may be blocked),
check the list, one row and one drill-in, and that the console has no errors. The file carries
every field of the rows: name what private data is in it (people, emails, phones, internal
sources) and ask before it goes to anyone outside.
