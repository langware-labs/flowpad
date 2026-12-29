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
| **See and edit the agent** | `flow show file <agent>/agent.json` | 1. The agent's page opens beside the chat: its name at the top, then **Publish** and **Try it**, then where it is published. 2. Everything it is made of is in **☰ › Settings**: **About** (description, first message), **Agent instructions** (the system prompt), **Channels**, **Harness**, **Environment**, **Advanced**. |
| **Chat with it** | `flow show view home` | 1. On Home ("Hey …"), under **Agents**, find the agent's tile — not the project's asset page. 2. Click the tile — a new chat with the agent opens. (The pencil on the tile edits it instead.) |
| **Turn auto-launch on** | `flow show view "assets/editor/agent/typeid/agent-<id>?tab=advanced"` | 1. **Settings › Advanced** is open. 2. Under **Start**, switch **Open when the project opens** on. 3. Fill **Say this first** with the first message (every new session sends it). |
| **Re-test auto-launch** | `flow show view "assets/editor/agent/typeid/agent-<id>?tab=advanced"` | 1. In **Settings › Advanced**, under **Start** it says **Already launched in this project**. 2. Click **Reset**. 3. Open the project again — the agent starts. |
| **Give it a channel** | `flow show view "assets/editor/agent/typeid/agent-<id>?tab=channels"` | 1. **Settings › Channels** is open. 2. Next to the channel (Email, Slack, WhatsApp, …), click **Connect** and finish its steps. Flowpad conversations need no step: a cloud deployment adds that channel itself. |
| **Change its worker** | `flow show view "assets/editor/agent/typeid/agent-<id>?tab=harness"` | 1. **Settings › Harness** is open. 2. Pick the **Worker type** (and **Model size**, **Model provider**). 3. Each one is **Recommended**: whoever runs it may change it. **Enforced** locks it. The next chat starts on it. |
| **Schedule it** | `flow show view home` | Deploy first — a schedule runs on a deployment. 1. Under **Agents**, click the pencil on the agent's tile (the panel needed here is not shown beside a chat). 2. In the left panel **Agent resources**, next to **Schedules**, click **+**. 3. Click **Add schedule**, write the prompt, pick **Runs on** and when, then **Create**. 4. **Run now** tries it once. |
| **Publish it** | `flow show view "assets/editor/agent/typeid/agent-<id>?deploy=1"` | 1. The publish card is open (or click **Publish** at the top of the agent's page). 2. Pick **Flowpad cloud** (we run the machine) or **Your own machine**. 3. On Flowpad cloud, pick the machine: an hourly small one is already picked. Click **Next**. 4. Pick **Shared** (all users work with the same agent) or **Private** (every user works on their own copy). Both are shared by name, with codes or with a link. 5. Click **Environment** to fill in secrets and values — a red number is how many required ones are missing. 6. Click **Publish** (**Publish anyway** while some are missing; they can be set later in **Settings › Environment**). To run on this computer instead: the project's deployments page, turn on the **This computer** switch. |
| **Update a published agent** | `flow show file <agent>/agent.json` | 1. Under **Published**, click **Update** on its card: the change goes to the same machine. |
| **Give it credentials** | `flow show view "assets/editor/agent/typeid/agent-<id>?tab=env"` | 1. **Settings › Environment** is open. 2. On a row marked **Not in this project**, click **Declare**. 3. Click **Set value** (or **Use mine**) on each missing one. 4. **Add variable** adds one of your own. |
| **Let people in with codes or a link** | `flow show file <agent>/agent.json` | For an agent published on any machine, its owner's own one too. 1. Under **Published**, click **Share** on its card. 2. **Invite codes**: make the codes and copy each link now, they are shown once. **Public link**: click **Copy link**. Nobody signs in. Published as **Private**, each person gets their own machine; as **Shared**, they all enter the same one and can do anything on it: on **Your own machine**, that is the owner's files and terminal. 3. To revoke a code or turn the link off: open the card, **People**. |
| **Share it with people by name** | `flow show file <agent>/agent.json` | 1. Under **Published**, click **Share** on its card. 2. Pick people by name or email, then click **Add**. Each signs in with that email and enters the machine: their own (**Private**) or the one everyone shares (**Shared**). 3. To take someone out: the **x** beside their name. |
| **See its runs** | `flow show view process-runs` | 1. Each row is one run; open it to read the transcript. |
| **No model set up yet** | `flow show view llm-setup` | 1. Choose a model provider and connect it. Agents cannot run until one is set up. |
| **Which machine runs it** | `flow show view machine` | 1. This computer's status and what is running on it. |

If a label here is not on the screen, say what you expected and ask the user what
they see — the app moves faster than this table.
