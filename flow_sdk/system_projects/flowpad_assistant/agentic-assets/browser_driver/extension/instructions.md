It is the user's own Chrome, through the Claude in Chrome extension. Drive it with the `mcp__claude-in-chrome__*` tools.
- It is the user's real browser, with their sign-ins and their open tabs. Work in a tab you opened; leave theirs alone.
- Before your first browser action, check which profile you are really in: run `flow browser verify` and open its `whoami_url` in a tab of your own. `match: true` means you are in your browser. Anything else was reported on its row for you: stop and tell the user.
- When a call fails because the extension is not connected, tell the user: they can reconnect it, or switch to another browser, from the browser menu in Flowpad's footer.
