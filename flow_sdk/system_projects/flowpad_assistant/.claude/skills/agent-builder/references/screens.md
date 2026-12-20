---
id: 7be5b1ba-5dca-4b62-bbd3-ecdf706c5211
---
# Screens — open it, then say what to click

Open the screen with `flow show`, then give the numbered clicks below in the user's
words. `flow show` exiting `0` means the screen was recorded, not that the user looked
at it.

`<agent>` is the agent folder's absolute path; `<agent-typeid>` is what
`flow record index <agent> --types agent` printed. For any screen not listed here,
the `flowpad-navigation` skill has the full screen table.

| Task | Open with | Tell the user |
| --- | --- | --- |
| **See and edit the agent** | `flow show file <agent>/agent.json` | 1. The agent's page opens beside the chat. 2. The title and avatar are at the top; **Settings** holds the description. 3. **Build** holds its **Instructions** (the system prompt), folded: click the title to open them. Under them is the chat that tries it. |
| **Chat with it** | `flow show view home` | 1. On Home ("Hey …"), under **Agents**, find the agent's tile — not the project's asset page. 2. Click the tile — a new chat with the agent opens. (The pencil on the tile edits it instead.) |
| **Turn auto-launch on** | `flow show file <agent>/agent.json` | 1. Open the **Settings** tab. 2. Open **Advanced**. 3. Under **Start**, switch **Open when the project opens** on. 4. Fill **Say this first** with the first message (every new session sends it). |
| **Re-test auto-launch** | `flow show file <agent>/agent.json` | 1. On the **Settings** tab, open **Advanced**: under **Start** it says **Already launched in this project**. 2. Click **Reset**. 3. Open the project again — the agent starts. |
| **Give it a channel** | `flow show file <agent>/agent.json` | 1. At the top of the agent's page, in the row of channel icons, click **+** (or the channel's own icon). 2. Pick the channel (email, WhatsApp, …). 3. Finish its setup. Flowpad conversations need no step: a cloud deployment adds that channel itself. |
| **Change its worker** | `flow show file <agent>/agent.json` | Only for an agent running on this computer (else set `worker_type` in `agent.json`). 1. On the **Deployments** tab, open **This computer**. 2. Click **Settings**, then **Advanced**. 3. Next to **Worker**, click **Change**, pick the worker, **Save**. The next chat starts on it. |
| **Schedule it** | `flow show view home` | Deploy first — a schedule runs on a deployment. 1. Under **Agents**, click the pencil on the agent's tile (the panel needed here is not shown beside a chat). 2. In the left panel **Agent resources**, next to **Schedules**, click **+**. 3. Click **Add schedule**, write the prompt, pick **Runs on** and when, then **Create**. 4. **Run now** tries it once. |
| **Deploy it** | `flow show view "assets/editor/agent/typeid/agent-<id>?deploy=1"` | 1. The deploy card is open (or click **Deploy** at the top of the agent's page). 2. Pick **Flowpad cloud** (we run the machine) or **Your own machine**. 3. For Flowpad cloud: an hourly small machine is already picked; change it if needed, then **Next**. 4. Pick **Only me** or **My team**. 5. Click **Environment** to fill in secrets and values — a red number is how many required ones are missing. 6. Click **Launch** (**Launch anyway** while some are missing; they can be set later on the **Settings** tab). To run on this computer instead: the project's **Deployments** page, turn on the **This computer** switch. |
| **Update a deployed agent** | `flow show file <agent>/agent.json` | 1. At the top of the agent's page, click **Update**: the change goes to the same machine. On several machines it opens **Deployments**: click **Update** on the one to change. |
| **Give it credentials** | `flow show file <agent>/agent.json` | 1. Open the **Settings** tab, **Environment**. 2. On a row marked **Not in this project**, click **Declare**. 3. Click **Set value** (or **Use mine**) on each missing one. |
| **Share a launch link** | `flow show file <agent>/agent.json` | 1. At the top right, click **⋯**, then **Share…** (an unpublished agent is published there first). 2. Add people, or let anyone with the link view it. 3. Click **Copy link** — people its project is shared with can launch it from there. |
| **See its runs** | `flow show view process-runs` | 1. Each row is one run; open it to read the transcript. |
| **No model set up yet** | `flow show view llm-setup` | 1. Choose a model provider and connect it. Agents cannot run until one is set up. |
| **Which machine runs it** | `flow show view machine` | 1. This computer's status and what is running on it. |

If a label here is not on the screen, say what you expected and ask the user what
they see — the app moves faster than this table.
