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
| **See and edit the agent** | `flow show file <agent>/agent.json` | 1. The agent's page opens beside the chat. 2. The title and avatar are at the top; **Settings** holds the description. 3. **Instructions** holds the system prompt. |
| **Chat with it** | `flow show view home` | 1. On Home ("Hey …"), under **Agents**, find the agent's tile — not the project's asset page. 2. Click the tile — a new chat with the agent opens. (The pencil on the tile edits it instead.) |
| **Turn auto-launch on** | `flow show file <agent>/agent.json` | 1. Open the **Settings** tab. 2. Switch **Auto-launch on project open** on. 3. Fill **Auto prompt** with the first message (every new session sends it). |
| **Re-test auto-launch** | `flow show file <agent>/agent.json` | 1. On the **Settings** tab it says **Already launched in this project**. 2. Click **Reset**. 3. Open the project again — the agent starts. |
| **Give it a channel** | `flow show file <agent>/agent.json` | 1. At the top of the agent's page, in the row of channel icons, click **+** (or the channel's own icon). 2. Pick the channel (email, WhatsApp, …). 3. Finish its setup. Flowpad conversations need no step: a cloud deployment adds that channel itself. |
| **Change its worker** | `flow show file <agent>/agent.json` | Only for an agent running on this computer (else set `worker_type` in `agent.json`). 1. On the **Deployments** tab, open **This computer · not in the cloud**. 2. Click **Settings**, then the **Config** tab. 3. Next to **Worker**, click **Change**, pick the worker, **Save**. The next chat starts on it. |
| **Schedule it** | `flow show view home` | Deploy first — a schedule runs on a deployment. 1. Under **Agents**, click the pencil on the agent's tile (the panel needed here is not shown beside a chat). 2. In the left panel **Agent resources**, next to **Schedules**, click **+**. 3. Click **Add schedule**, write the prompt, pick **Runs on** and when, then **Create**. 4. **Run now** tries it once. |
| **Deploy it** | `flow show file <agent>/agent.json` | 1. At the top of the agent's page, click **New deployment**. 2. Pick **Flowpad cloud** (we run the machine) or **Your own machine**. 3. For Flowpad cloud: pick **Billing** and **Size**, then **Next**. 4. Pick **Only me** — **My team** only if the user asked for the team to use it. 5. Click **Environment** to fill in secrets and values — a red number is how many required ones are missing. 6. Click **Launch** (**Launch anyway** while some are missing; they can be set later on the **Env** tab). To run on this computer instead: the project's **Deployments** page, switch **Run on this computer**. |
| **Give it credentials** | `flow show file <agent>/agent.json` | 1. Open the **Env** tab. 2. On a row marked **Not declared**, click **Declare**. 3. Click **Set** (or **Use mine**) on each missing one. |
| **Share a launch link** | `flow show file <agent>/agent.json` | Only when the user asked to share it. 1. On the **Settings** tab, under **Visibility Settings**, publish the agent, then share it. 2. Copy the **Launch link** — people its project is shared with can launch it from there. |
| **See its runs** | `flow show view process-runs` | 1. Each row is one run; open it to read the transcript. |
| **No model set up yet** | `flow show view llm-setup` | 1. Choose a model provider and connect it. Agents cannot run until one is set up. |
| **Which machine runs it** | `flow show view machine` | 1. This computer's status and what is running on it. |

If a label here is not on the screen, say what you expected and ask the user what
they see — the app moves faster than this table.
