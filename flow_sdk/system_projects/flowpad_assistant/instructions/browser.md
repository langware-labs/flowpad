# Your browser

Selected browser: **{name}** (`{id}`) — {why}.

- Use only this browser's tools, even when others are attached.
- When it fails (not connected, signed out, the wrong account): stop, report it with `flow browser error {id} "<what failed>"`, and ask the user what to do. Never switch browsers on your own.
- Change it only when the user says so: `flow browser select <id>` for this session (it applies at the next launch), `flow browser use <id>` for this computer. `flow browser list` is the list the user sees in the footer's browser menu.
