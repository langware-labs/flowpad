# Mode: `fetch <scenario> <what…> [--into <root>]` — bring a scenario's data in

> Ground rules (inline by design): docit never rewrites code — code violations are
> reported, never patched; only docs are edited. Integrate edits in place (no
> changelogs, no "as of \<date>" bullets, no appended "Update:" sections). Never
> edit generated frontmatter (`id`, `inputs_hash`, `generated_at`) and never change
> a doc's `id:`. Never widen scope beyond the change set. At most ~8 doc files
> edited per run.

`fetch` gathers the material of one scenario — conversations (email, Slack,
WhatsApp, Telegram, LinkedIn), charts, HTML pages, mocks, plain files — into one
folder, each item as a templated `item.md` with its originals beside it, so an
agent can navigate it through the same `index.md` chain as the docs.

`<root>` defaults to `notes` (repo root, gitignored: fetched messages carry
people's names and addresses and are never committed). `<scenario>` is a short
name; it becomes the folder `notes/<scenario>/`.

## Layout

```
notes/<scenario>/
  <scenario>.md                     the brief: what this scenario is and where its items came from
  <channel>/<YYYY-MM-DD>-<slug>/    email | slack | whatsapp | telegram | linkedin | chart | html | mock | file
    item.md                         rendered by the script — never written by hand
    <originals>                     attachments, the page, chart.json, the mock folder
```

## Protocol

1. **Brief.** Write a brief JSON (`title`, `purpose`, `sources`) and run
   `python3 .claude/skills/docit/scripts/fetch_item.py --scenario <s> --root <root> --brief brief.json`.
2. **Each item.** Read it from its source (table below), build one item JSON, and pipe it to
   `python3 .claude/skills/docit/scripts/fetch_item.py --scenario <s> --root <root>`.
   It prints the item folder. Running it again for the same `provider` + `ref`
   updates that folder in place — never mint a second one by hand.
3. **Report.** `python3 .claude/skills/docit/scripts/docs_index_report.py <root>` and
   list what was fetched (channel → title → folder). Do not run `index full <root>`
   unless asked — it costs about two LLM calls per item.

Item JSON — `files` and message `files` are absolute paths already on this machine:

```json
{"title": "Acme invoice dispute", "channel": "email", "provider": "gmail",
 "ref": "<conversation id | path | url>", "permalink": "https://…",
 "participants": ["Ada <ada@x.io>", "Eran"], "occurred": "2026-11-28 → 2026-11-30",
 "messages": [{"at": "2026-11-28 09:14", "author": "Ada <ada@x.io>", "body": "…", "files": ["/abs/invoice.pdf"]}],
 "content": "", "files": [{"path": "/abs/thread.eml", "what": "raw message"}]}
```

Conversation channels fill `messages` (rendered under `## Conversation`); chart,
html, mock and file fill `content` (rendered under `## Content`).

## Where each kind comes from

| Kind | Read from | `content` / originals |
| ---- | --------- | --------------------- |
| email, slack, whatsapp, telegram, linkedin | `flow conversation show <id> --json` — data a data source already synced; `flow conversation message <id>` for a message's files. `ref` = the conversation id | Attachments are local paths: pass them in the message's `files` |
| chart | the chart's folder (`CHART.md`, `chart.json`, `.html`) | `content` = `CHART.md`'s text; pass `chart.json` and the `.html` as files — `CHART.md` itself is never copied (it would register a second chart) |
| html / URL | a local path, or download it into a scratch dir first | `content` = the page text by the "URL → markdown doc" rules of the `building-deliverables` skill; the page (and its assets folder) as files |
| mock | the `mockify` output folder | `content` = one line per screen (title + what it shows); the whole folder as one file entry |
| file | any local file | `content` = a short description; the file itself |

A channel that is not connected (no data source, nothing synced) → stop and point
the user at the `connect-data-source` skill. Fetch never opens a second way into
a mailbox or chat.

## What the script guarantees

- Copied `.md` lose their `id:` line, so no fetched file claims an entity's id.
- A copied folder with no markdown gets an `index.md` with `manual: true`, so the
  index rebuild skips it instead of spending a call on raw assets.
- `## Files` lists size and sha256 of each original, so a re-download changes
  `item.md` and stales the index.

## Reading it back

Agents enter at `<root>/index.md` (built by `index full <root>`), not
`docs/index.md` — `notes/` is gitignored, so the `docs` walk never reaches it.
