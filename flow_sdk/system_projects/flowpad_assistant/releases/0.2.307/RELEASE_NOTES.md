---
release: 0.2.307
from: v0.2.306
to: HEAD
source_hash: b03146acafffb804
---

# Flowpad 0.2.307

*Released Dec 29, 2026*

## New
- **Sharing an agent** — sharing an agent now shares its project, as Can view or Can edit. The invite names the agent and opens it.
- **Working on one project together** — several people can publish the same project. What the others published comes into your folder together with your own changes, and only when two of you changed the same lines are you asked whose version stays.
- **Editors and deployments** — an editor of a project can bring the owner's shared deployments to the version they published.
- **Shared deployments** — share one by public link or invite codes too, not only by name. People now open the shared machine itself, on the agent's page, also when it runs on your own machine. Only people added by email sign in.

## Improved
- **Agent page** — it saves by itself a moment after you stop typing, when you switch a settings tab and when you leave the page.
- **Slack agents** — you pick who may write to the agent by name, from the people of your workspace and of the channel.
- **Help requests** — the diagnosis keeps looking until the cause is proven, checks whether a reported freeze was a real one, and brings the reports and log lines from the time of recent freezes and crashes.
- **Moving a deployment to your own machine** — it first says who comes along, and asks what to do with an open link or invite codes.
- **Root cause analyses** — an analysis can now have a title.

## Fixed
- **Publishing a project** — it no longer removes what other members published since your last publish.
- **Shared projects** — a member's copy keeps receiving the owner's updates, and an agent published by someone else no longer appears twice or changes your file back to older values.
- **Removed access** — when you remove someone's access to a machine, the page they have open stops working at once.
- **Chat** — a chat takes messages again after background work that started more work, instead of staying on "Working".
- **Agent replies** — a very long answer reaches the conversation whole, not only its last part.
- **Desktop app** — a window you are not using is no longer restarted as if it had frozen.
- **This computer switch** — it always runs an agent, and asks which one when the project has several. Before, it could be on with nothing running.
- **Help requests** — a request says its diagnosis arrived once it does, the diagnosis is shown as Flowpad's and not under a person's name, and a reconnect no longer sends the request before its diagnosis.
- **Message links** — the page a message link opens has its design back.
- **Hebrew and Arabic** — the buttons over a message no longer cover its first words, and the buttons of a confirmation no longer touch.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)
