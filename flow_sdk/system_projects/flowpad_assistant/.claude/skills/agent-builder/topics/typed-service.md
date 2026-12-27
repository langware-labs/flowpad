---
id: c6dd1677-6502-4d36-95e8-5036b01e58bc
---
# Topic: a typed service agent

> **Ground rules (inline by design, repeated in every mode and topic file):**
> **1. The user decides; you propose.** Ask one short batch of questions, then write
> only what they agreed to — a guessed persona is a rewrite later.
> **2. You write files; the user clicks.** For an in-app step, open the screen with
> `flow show` and give numbered clicks from `references/screens.md`, then report the
> step as done once the user confirms it — only they can see the screen.
> **3. Hard limits live in the prompt.** A field marked *declared* in
> `references/agent-json.md` is saved but never applied, and `permission_mode` is no
> limit either: a chat worker runs headless, so any value but the default denies every
> tool — the agent cannot even `flow show` its own page. Write each limit into the prompt;
> the one enforced tool limit is `disallowed_tools` on a Claude worker — use it too for a
> command the agent must never run.
> **4. Done means a reply the user saw.** An agent is finished after a test round the
> user ran (`references/validation-loop.md`), not when its files exist. Before you call
> it done, check the agent's output against its source (the real logs, API or file it
> reports on): the counts and the items must match, not only look plausible.
> **5. Deploying, credentials, email and phone reach real people.** Do them only on
> the user's explicit go, after saying who will be reachable.
> **6. Private unless told otherwise.** Every agent and every deployment starts private: open
> to its owner and whoever its project is shared with, answering on its `chat` and its
> channels only. Publish it, share it with a team,
> or open an `app` page, an `admin` page or any other port only when the user asked for that
> one thing in their own words — never as a default, a convenience or a guess.

Code calls this agent like a function: a value in, a value out. The caller passes an
`input`, the agent writes an `output` of a declared shape, and the call returns it.


## FlowCall integration

Use this agent recipe when model reasoning is the work. For a deterministic function, routing, or list transformation, use the [FlowCall block recipe](../../../../docs/Getting%20Started/FlowCall.md): a ComputeOp with declared shapes and call.py. ComputeOp.call supports typed input through the existing TypeScript run action; the Agent.run prompt-only limitation below is specific to that API. Consume completed declared output, not launch admission or reply text parsed as JSON.

## Ask

- What goes in? Name each field and its type.
- What must come back? Name each field and its type — this is the contract the
  caller codes against.
- What should it do when the input is valid but it cannot produce an answer?

## Build

1. Declare the shapes in `agent.json` (`references/agent-json.md` → *Shape forms*):
   ```json
   { "input": { "cv_text": "string" }, "output": { "score": "int", "reasons": ["string"] } }
   ```
2. The prompt says what the job is and how to judge the input. It does not need to
   describe the output files — the run tells the agent the exact layout to write.
3. A call with an input that does not match `input` is refused before anything runs;
   a run that writes no output, or the wrong shape, comes back as not-yet with the
   reason, never as a half value.

## The call

Show the user a runnable snippet with `flow show snippet`, run it yourself once with
`flow snippet run <path>`, then let them press Run. The file runs as written, so it is
a whole program:

```bash
flow show snippet --lang py --name call-<name> <<'SNIP'
# %% flowpad:hidden
import asyncio
from flow_sdk.builtin.agent import Agent
from flow_sdk.schema.data_spec import DataSpec
# %% flowpad:snippet
async def main():
    agent = await Agent.by_name("<name>")
    CvIn = DataSpec.parse(agent.input)        # the declared input shape, as a class
    answer = await agent.launch("Score this CV", input=CvIn(cv_text="…"), wait=True)
    print(answer.ok)       # True when the output matched the declared shape
    print(answer.value)    # the output, loaded as the declared shape
    print(answer.text)     # the agent's last message

asyncio.run(main())
SNIP
```

- `input` is a value: an instance of the declared schema. Today a plain dict fails
  before the run. Build the schema class from the declared shape as above, or pass an
  instance of your own `DataSpec` subclass.
- Without `output_spec=`, the agent's declared `output` applies; pass
  `output_spec=` to ask for a different shape on one call.
- The same contract without a saved agent is `AgenticProcess.run(instruction,
  input=..., output_spec=...)`.
- From TypeScript, `Agent.run(prompt)` takes a prompt only — typed input and output
  are Python-side today. Say so if the user's caller is a web page.
- Worked example with a CV shape, in a Flowpad source checkout only:
  `docs/snippets/processes.md`, section *Typed folder in, typed folder out*.

## Test

Have the user press Run three times, changing only the input: a normal input
(expect the value), an input of the wrong shape (expect a refusal before the run), and
an edge case the prompt must handle (expect a sensible value or a clear not-yet).
