---
id: 5c0e4b8a-6a1d-4f3e-9b72-3d8f1a2c7e45
name: langit
description: >-
  Records an owner's design as checked statements, one at a time: write it into a
  `statements` block in the repo docs, check it against the code today (pass or a
  list of issues), cross-check it with the statements it depends on, and update
  the `requirements` that follow. Statements are the architecture, requirements
  the implementation. `langit capture <topic>` writes the rules the code and docs
  already follow as proposed statements and takes the owner through them.
  `langit check` validates every block, `langit show <tag>` reads one.
  `langit map <subject>` reads a subject's documents and shows, on a screen beside
  the chat, the tags that cover them: the ones the project has, and new ones that
  are saved only when the person approves them. Triggers on "statement: ...",
  "S1: ...", "let's close the principles one by one", "record this as a
  statement", "capture what we already have as statements", "langit", "check the
  statements", "map <subject> to tags", or "which tags do these documents need".
tags: ''
eval: 'false'
version: 1
---

# Langit — an owner's statements, checked one at a time

The owner states the design one sentence at a time. You record each statement,
check it, and keep everything that depends on it true. You never add a statement
of your own, except as a proposal the owner asked for (`langit capture`).

The project's statement docs are its **lw** (langware): a collection organised into a dependency
tree by tags, like software packages. Everything is read and written with the statement commands of `flow tag`, run from
inside the project; it reads the project's `docs` folder (`--root <folder>` to point elsewhere)
and needs no running Flowpad.

## The model

| Thing | What it is | Fields |
|---|---|---|
| **Statement** | Architecture: what is true by design | `text`, `basis` (`stated`, `proven` or `proposed`), `issues` (optional), `about` (optional), `exceptions` (optional) |
| **Exception** | A case the owner allows although it breaks the statement | `text`, `why` (optional), `about` (optional) |
| **Requirement** | Implementation: what must be built | `text` |
| **Block** | A fenced YAML `statements` block | `tag`, `depends_on` (tags), `statements`, `requirements` (optional) |
| **Doc** | A plain doc anywhere in the project's docs, holding several blocks | frontmatter `tags`, `depends_on` (optional) |

- A statement has **no id** and **no requirements**. A dependency names a **tag**: a block's or a doc's.
- A statement with no `issues` **passes**: nothing in the code today violates it. Each issue is one sentence saying what violates it.
- `exceptions` are granted by the owner only. A case an exception covers is not an issue and needs no requirement. When a violation looks intended, ask in the chat whether it is an exception; never write one the owner did not say, in capture either.
- `about` lists the files a statement is about: `"flow_sdk/utils/machine_id.py"` or `"flow_sdk/utils/machine_id.py:29"`, relative to the project root.
- A tag of **another project** is written with its namespace: `--<package>--.<tag>`, and that project must be in this project's `flow.json` dependencies. Tags of this project are written bare.
- Requirements are the `requirements` list of the statements block they implement. There is no requirements block.
- `basis: proposed` (blue) = written by you. It is the default: leave `basis` out and `flow tag put` fills it in.
  `basis: stated` (green) = the owner marked it so on the statement's card in the app; you never do (Rules).
  `basis: proven` = a test or a proven root cause shows it. Never treat a proposed statement as decided.

````
```statements
tag: machine_access.remote_control
depends_on:
  - machine_access.privileged_access
statements:
  - text: Remote control is flow connect with a node created locked.
    basis: proposed
    issues:
      - No node carries a "locked" setting.
requirements:
  - text: The node's creation config says "locked", and the worker enforces it.
```
````

## Modes

| Invocation | What it does |
|---|---|
| `langit <topic>`, or the owner asks to record a statement | Start or continue a statements doc (below) |
| `langit capture <topic>` | Write what is already built as `proposed` statements, then review them with the owner one after the other (Capture, below) |
| `langit map <subject>` | Show the tags that cover a subject's documents on a screen, for the person to approve (Map, below). It writes no statements |
| `langit check` | `flow tag check`; report its output |
| `langit show <tag>` | `flow tag show <tag>`: the block (or, for a doc tag, every block of the doc), then the blocks it depends on, then the blocks that depend on it |
| `langit tree <tag>` | `flow tag tree <tag>`: the dependency tree under a tag; for a doc tag, the doc's blocks and theirs |
| `langit list` | `flow tag blocks`: every doc that holds blocks, with its tags |

## What it builds on

A dependency that is missing costs the owner later: when a rule changes, nothing says what else was built on it. So
look for it every time you create a doc or a block; never leave it for the owner to notice.

1. `flow tag blocks` lists every doc with its blocks. Pick the ones that may define what yours takes for granted, and
   read them: `flow tag show <tag>`.
2. A statement of yours **builds on** a block when it uses a term that block defines, or would have to change if that
   block's rule changed. Being about a similar subject is not enough.
3. Name the narrowest tag: the block, and a doc's own tag only when you build on the doc as a whole. Leave out what is
   already reached through another dependency, and never name a block that builds on yours (`flow tag check` refuses the loop).
4. Nothing to build on: leave `depends_on` out, and say so in the reply.

## Starting

1. **Find the doc.** Use the doc the owner names. Otherwise run `flow tag blocks` to see whether the topic already has a doc; if not, create one where the project keeps the docs of that subject (any folder under its docs), named `<slug>.md` (slug: up to 3 words, snake_case, the topic; the doc tag is the slug):

   ```markdown
   ---
   title: <Topic>
   tags:
   - <doc tag, e.g. machine_access>
   depends_on:
   - <tag of a block or a doc the topic builds on>
   description: <one sentence: what these statements govern>
   ---
   # <Topic>

   > Statements by the owner. Do not edit without the owner's approval.
   ```

   Do not write an `id:`; indexing adds it. Fill `depends_on:` as in "What it builds on"; when the topic builds on nothing, leave the key out. After writing the doc, create its tag once: `flow tag create <doc tag> --title "<Topic>" --description "<one sentence>"` (running it again for an existing tag is harmless). Block tags need no creating.
2. **Read what is already stated** (skip for a doc you just created): `flow tag show <doc tag>` prints every block of the doc and every block they depend on.

## For every statement the owner gives

Do steps 1 to 3 before answering, one statement at a time. They are thinking and reading: nothing is written. Step 4 runs only after the owner approves the exact text you showed.

A sentence the owner says in a discussion (a question, an idea, "what about X", a clarification of one) is **not** a request to record it. Answer it. Record it only when the owner says to record it, or says yes when you ask.

1. **Place it.** Keep the owner's meaning and words; fix only spelling and grammar. Choose its block: the existing block that is about the same subject, or a new block `<doc tag>.<subject>` when the statement brings a new subject. Set `depends_on` as in "What it builds on": for a new block always, and for an existing one when the statement brings a new dependency.
2. **Check it against today.** Read the code the statement is about. The statement passes, or it gets `issues`: one sentence each, naming the file and what it does (`flow_sdk/utils/machine_id.py:29 never reads ~/.flow/machine_id`). Record only what the code shows, not what you infer from it. A violation you found in another repository is an issue too: name the repository in the sentence; `about` is for this project only. When the code does part of what the statement says, the missing part is the issue. If you could not check a statement, or a part of it (the code is not in this project), say which part under "Today" and record issues only for what you saw.
3. **Cross-check it with the past.** Run `flow tag show <block tag>` (for a new block, show the blocks it will depend on) and compare the statement with every statement printed.
   - **It contradicts a `stated` statement:** show both sentences and the change you suggest to the earlier one, and wait until the owner has made it by hand (Rules). Then write the new statement; do not argue it.
   - **It contradicts a `proposed` or `proven` statement:** the new statement wins. Rewrite the earlier one, or leave it out of its block when nothing of it remains, and say which one changed.
   - **A statement that other blocks depend on was replaced:** their statements were checked under the old meaning. Check each of them against the code again and update its `issues`; do not touch its text.
   - **It does not contradict a statement but takes away its reason** (for example a block built on the statement just replaced): leave that statement's text alone. Name it in the reply under "To decide".
4. **Show, then write.** Show in the chat the exact text of the statement, its issues, the requirements, and every earlier statement you would change or remove. Stop there. Only after the owner says yes to that text, put the statement's block, any earlier block you changed, and the requirements:
   - Every issue means something must be built. Write it as a requirement, one sentence saying what must change and where, in the `requirements` list of this statements block.
   - Do not repeat a requirement that a block this one depends on already states; one requirement, in the block of the statement it mostly serves.
   - Remove requirements the new statement makes unnecessary.

Write each block with `flow tag put`, never by editing the YAML by hand. It replaces the block that has the tag, or adds it at the end of the doc, lists the block's tag in the doc's frontmatter `tags` (which is what makes `flow tag get <tag>` find the doc), and leaves the body of the doc untouched (the header may be re-wrapped, and Flowpad adds an `id:` to a new doc on its own):

```bash
flow tag put --doc <path to the doc> \
  --kind statements --tag <block tag> \
  --json '{"depends_on": ["<tag>"], "statements": [{"text": "…", "issues": ["…"]}], "requirements": [{"text": "…"}]}'
```

`--json` carries the **whole block** (every statement in it, old and new), not only the new one; a statement, a requirement or an exception you leave out is gone. `put` prints each exception it removed (`REMOVED an exception of …`): if the owner did not ask for that, put it back at once. `put` checks the doc before it writes: a refused put prints the reason and writes nothing; fix the block and run it again. When it is refused over a `stated` statement (Rules), put that statement back as it was, or, for one that was not `stated` before, leave `basis` out. Write a block before the blocks that depend on it.

To delete a whole block: `flow tag drop --doc <path> --tag <block tag>`. It is refused while another block depends on it (change or remove that one first), and while it holds a `stated` statement.

**Then answer, in a few lines** (before approval the first line is **To record:**, and nothing is written yet):

- **Recorded:** the statement and its block tag. It is `proposed`: the owner marks it `stated` on its card.
- **Builds on:** the tags in the block's `depends_on`, or "nothing"; for a new doc, the doc's too.
- **Today:** pass, or the issues.
- **Past:** agrees, or which earlier statement changed and how.
- **Follows:** the requirements added or removed.
- **To decide:** only when step 3 found a statement whose reason is gone; one line each.
- **Not done:** only when a step could not run (a command that failed or is not available).

## Capture: start from what already exists

`langit capture <topic>` is for a design that is built but was never stated. You write the rules the code and the docs already follow as `proposed` statements, in dependency order, and the owner then decides each one. It is the owner's ask for proposals and the approval to write them as `proposed`, and only that: capture adds proposed statements, and changes or removes nothing that is already in the doc.

When the doc already has proposed statements, ask the owner whether to review them (step 5) or to capture more.

1. **Read the sources.** What the owner names (files, a doc, the findings of this session); otherwise the code and the docs of the topic. Start with the rules that are already written down (a `CLAUDE.md`, the topic's docs), and read the code they are about. Find or create the doc as in Starting, and read what is already stated.
2. **Write each rule as one statement.** One sentence saying what is true by design today, with `about` naming where you saw it.
   - A rule, not an inventory: one statement for "rows live in the instance, never in git", not one per folder.
   - What exists, not what you would choose: never a fix, a plan or a new design.
   - A finding is not a statement. "X is stored in two places" is an issue of the statement that says where X is stored.
   - Most of the code follows a rule and some does not: the rule is the statement, and each place that breaks it is an issue.
   - The code does one job in two ways and neither is the rule: write both, and name the pair under "To decide".
   - The code follows no rule at all for a subject: write nothing, and name the subject under "No rule today".
   - Leave out what is already stated. A rule that contradicts a `stated` statement is not written either: name it under "To decide" (the code disagrees with what the owner stated).
3. **Order them.** Group the statements in blocks by subject, `<doc tag>.<subject>`. A block depends on the blocks whose statements it builds on, in this doc and in the project's other docs ("What it builds on"): what a thing is, before where it lives, before who may change it. Inside a block the most basic statement is first.
4. **Check and write.** Check every statement against today (step 2 of "For every statement the owner gives"); that is what gives it its issues. Then put the blocks, a block before the blocks that depend on it, with no `basis`. Write no requirements: the owner has not answered yet, so nothing follows from them. Run `flow tag check`, then answer:
   - **Captured:** the doc, and each block in order with its number of statements.
   - **Builds on:** what the doc depends on, and each block with its `depends_on`, or "nothing".
   - **Today:** how many pass, how many have issues.
   - **To decide:** each pair that contradicts, one line.
   - **No rule today:** each subject with no rule and what the code does instead, one line.
   - **Not checked:** what you could not read.
5. **Review, one after the other.** In the order of step 3, show the next proposed statement: its number out of the total, its text, its issues, and the requirements that would follow from them. Show one, and wait. The owner's answer is one of:
   - **Yes:** its issues become requirements (step 4 of "For every statement the owner gives"). The owner marks it `stated` on its card.
   - **Other words:** that is a statement the owner gave. Take it through the four steps; it replaces the proposed one.
   - **No:** put its block without it. When it was the block's last statement, drop the block, after taking its tag out of the blocks that depend on it; name those blocks under "To decide".
   - **Later:** leave it `proposed` and go on.

   An answer for several at once ("1 to 5 yes", "the whole block") is the owner's to give; do not ask for one. After each answer say in one line what was written, then show the next. When none is left, go to Closing.

## Map: the tags of a subject

`langit map <subject>` reads the documents of a subject and shows the tags that cover them on a screen beside the chat:
the tags the project has, and new ones. **You create, change and attach no tag**, not with `flow tag` either: the
person edits, deletes or approves each one there. Its script is `"$FLOWPAD_PYTHON" <this skill>/scripts/tag_map_ctl.py`,
`CTL` below; run it from the project's folder. It prints one JSON object.

1. **Find the documents.** The ones the person names (a folder, files, conversations); otherwise the project's documents
   about the subject. A tag goes on what Flowpad keeps in this project: a file, or an item by its typeid. A markdown
   file is a document only inside a folder named `docs`, at any depth. When you cannot tell which documents are meant, ask.
2. **Read the tags there are:** `CTL tree` gives each tag's name, title, description, status and count.
3. **Read every document, whole.** Note what each one says about the subject. When there are too many to read yourself,
   share them out to subagents; each returns its notes per document, and you choose the tags.
4. **Choose the tags.**
   - A tag the project has fits when its description covers what you found: use it under its own name. The screen lists the
     documents it is on today, so it needs no `items`.
   - Otherwise propose a new tag. Its description is one sentence saying when it applies, clear enough that somebody
     else would put it on the same documents. Two tags never cover the same thing.
   - Keep the form the project's tags have: levels under levels, or side by side when they have none. A tag that only
     groups others has a title and a description, and no documents.
5. **Write the map** to a JSON file named after the subject, in a temporary folder, never in the project. `items` are paths or
   typeids, `noun` is what they are called, in plural. Leave colors out: they are chosen for you.

   ```json
   {"subject": "What our coding sessions leave behind", "noun": "documents", "tags": [
     {"name": "debt.missing", "title": "Missing", "description": "Clearly needed, and not there."},
     {"name": "debt.missing.feature", "title": "Feature", "description": "A part that was agreed does not exist.",
      "items": ["docs/sessions/gift-cards.md"]}]}
   ```
6. **Show it:** `CTL show FILE`. It lists what is wrong in `problems`, and opens the screen when there is nothing: fix the map
   and run it again until it opens. `map` is the file that is open.
7. **Answer in two sentences**, with the numbers `show` printed: "I read 36 session reports. 34 tags cover what they leave
   open: 7 you already have, and 27 are new." and "They are on the screen beside the chat. No new tag is saved until you
   approve it."

The person works in the open file (`map`): an edit, a tag they added and one they deleted are written there at once. When they
ask for a change in the chat, read that file again, change only what they asked for, and `show` it. Leave `approved` as it is: the screen's undo reads it. `notes` name what their own
tags lack: keep those tags, and put a description or documents on one only when they ask.

## Rules

- A typed record in a doc (a device, a brand, a provider) is a `card` block, not a statement: `id`, `kind` (a `data_schema` kind) and its fields, checked with `flow cards check` (`docs/glossary.md`, card / index table).
- **You never mark a statement `stated`.** Leave `basis` out for all of these: your own sentence, the owner's words you
  recorded, and a text the owner approved in the chat, in a mock or in a plan. Only the owner marks one `stated`, on its
  card in the app. `flow tag put` refuses it; never do it by editing the file, or by clicking the card for them.
- Your findings are issues and requirements. A statement of your own goes in only when the owner asks for proposals
  (`langit capture`, or in words).
- **A `stated` statement is the owner's.** You never reword, remove or downgrade one, not even when the owner asks for
  a new wording: show the wording, and they put it in on the statement's card in the app (Editor mode), or set its badge back to
  `proposed` there for you to change. Never get around a refused `put` or `drop` by editing the file.
- **No edit to a statements doc without the owner's explicit approval of that edit.** Adding, rewording,
  moving or deleting a statement, an issue or a requirement — yours or a reword the owner asked for — is
  first shown in the chat as the exact text, and written only after the owner says yes to it. "Make it
  clear" or "fix it" asks for a new wording to show, not for a write. A proposal approved for discussion is
  not approved for the doc. The one exception is `langit capture`: it writes `proposed` statements, and nothing else, without showing them first.
- **Record every statement the owner gave.** Before writing, re-read the conversation for statements already
  given (numbered lists, corrections, constraints such as "do not touch X") and record each one — a statement
  left in the chat is lost.
- **A statement is not a question.** Do not ask the owner to justify it. Ask only when you cannot tell what it means.
- **Keep the reply short.** No recap of earlier statements, no restating the method.
- **Prose around the blocks is the owner's.** Do not rewrite it.
- **Nothing is implemented here.** Requirements are a list, not a go-ahead.

## Closing

When the owner says the statements are closed, or the session's changes to the docs are done:

1. `flow tag check` must print `OK`. Fix every problem it lists.
2. Index every doc you added or changed, once, after all your changes: `flow record index <doc>`. This is what binds the doc to its tags, so `flow tag get <block tag>` finds it; confirm with one block tag.
3. When the project has a `docit` skill, run it:
   - docs were **edited**: `docit <the doc paths you changed>`;
   - a doc was **added**: also `docit index`. It reports whether the docs index is stale and writes nothing. Rebuilding the index (`docit index full`) costs model calls and touches other folders, so it is the owner's call: report that it is needed, do not run it unasked.
4. Report: the doc, the blocks and their tags, every block you added that builds on nothing, how many statements pass and how many have issues, how many are still `proposed`, the requirements list, every "To decide" item the owner has not answered, and what the docs step reported (or that it could not run).
