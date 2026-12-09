---
id: c83e3ce3-443a-4012-a3fe-d51fcc4529fb
name: askit
description: 'Asks the person a list of questions on one page and gets the answers back in this session. Every question
  has answers to pick ONE from, the one you recommend marked, an Other option and a note; the page has Pending /
  Done / All tabs, saves as the person goes, sends what is answered so far with Submit (a partial answer is
  fine) and always offers Copy answers. Use whenever you have two or more bounded questions, decisions or
  options for the person — "open questions", "ask me", "let me choose", a design review that ends in choices,
  the questions a plan needs before it starts. NOT for one quick question (ask it in your reply), comments on
  screens (mockify), or a real MCP App (mcp-ui).'
---

# askit — ask a list of questions, get the answers back

One page: the questions in order, each with its options. The person picks, adds a note where needed, and
presses Submit; the answers arrive here as a file. Nothing depends on the tab staying open or attached:
the page carries this session's id, keeps a draft, and can always copy the answers as text.

## 1. Write the questions (kind `askit.questions`)

```json
{"title": "Task, process, message",
 "questions": [
   {"id": "truth", "question": "Which side is the truth: the list or the edge?",
    "why": "Today the list on the entity is the truth and the edge is a copy.",
    "options": ["List travels, edge is read", "Edge is the truth", "As today"],
    "recommended": "List travels, edge is read"}]}
```

- **One decision per question**, answered by ONE option. Two to four options, each a few words that stand
  alone in the answers file. Never write an "Other" option — the page adds it, and its note is the answer.
- **`recommended`** is one of the options, word for word. Give one whenever you have a view; it is marked
  for the person, never chosen for them.
- **`why`**: one line of the context the person needs to choose — a number, what happens today. Not an essay.
- `id`: short and stable (`truth`, `q3`); the draft is kept per question id.
- Order the questions so an early answer does not invalidate a later one.

## 2. Build the page and show it

```bash
"$FLOWPAD_PYTHON" -I <this skill>/scripts/askit.py <questions.json> --out <your scratch folder>
# {"ok": true, "page": "<…>/askit-<slug>.html", "questions": 14, "session": "<this session>"}
flow show file <page>
```

A refused value lists every problem by name (`question 3 (owner): \`recommended\` … is not one of its
options`); fix the file and run it again. Then tell the person in one line that the questions are open
beside this session's tab, and stop: the answers come as a prompt.

Rebuilding the same questions keeps the person's draft; a changed question starts clean.

## 3. Reading the answers

The prompt is one line naming a file in this session's input folder. Read the file:

```
Answers — Task, process, message (4 of 14)
1. Which side is the truth: the list or the edge? → List travels, edge is read (recommended)
3. Is a helpdesk ticket a task? → No — it stays a conversation (recommended was: Yes — a task on that conversation)
2. Can a task belong to more than one conversation? → One conversation per task (recommended)
   note: unless it is a group task
4. Who asked and who owns: fields or edges? → Other: Edges where both ends have a node.
Not answered yet: 5, 6, 7, 8, 9, 10, 11, 12, 13, 14
```

- **Echo every answer back** in your reply, in order, so the person can catch a mistake. Say which ones
  differ from your recommendation.
- **Other** means the note is the whole answer. A note under a picked option qualifies that option.
- **A question not answered is still open.** Never fill it with your recommendation. Go on with what the
  answers settle; the person can answer more and Submit again — the next file holds everything answered so
  far, so the newest file replaces the earlier ones.
- If the person pastes the same text by hand (Copy answers), treat it exactly like the file.
