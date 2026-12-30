Connect your own Slack bot (replies come from the bot).

1. At https://api.slack.com/apps press **Create New App** → **From scratch**, and choose your workspace.
2. Under **OAuth & Permissions** add the Bot Token Scopes `channels:history`, `groups:history`, `channels:read`,
   `groups:read`, `chat:write` and `users:read` (it names the people you choose from).
3. Press **Install to Workspace** and copy the **Bot User OAuth Token** (`xoxb-…`).
4. In Slack, invite the bot to the channel: `/invite @<bot>`.

As an agent: pipe `SLACK_AGENT_BOT_TOKEN=<token>` into `flow credentials set slack_bot --stdin`, then confirm with
`flow credentials check slack_bot`. Never print or repeat a token.
